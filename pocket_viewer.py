"""Desktop Viewer for Pocket — an unofficial, third-party viewer for your own
Pocket AI recordings: summaries, mind maps, full transcripts, local
notes/tags, and AI-generated breakdowns, all pulled live from the Pocket
API. API keys are entered via Settings and stored per-user, never bundled
into the app. Not affiliated with or endorsed by Pocket AI.

Run: python pocket_viewer.py
"""
import json
import os
import queue
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import settings_store
from gemini_client import GeminiAPIError, breakdown_summary
from pocket_client import PocketAPIError, PocketClient


def resource_path(filename):
    # Bundled read-only assets (icon) live next to the source when running
    # from source, or under PyInstaller's onefile extraction dir (_MEIPASS)
    # when frozen -- distinct from settings_store's per-user writable dir.
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)


def _load_version():
    try:
        with open(resource_path("VERSION"), "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "dev"


APP_VERSION = _load_version()

THEMES = {
    "light": {
        "bg": "#f3f4f6",
        "panel_bg": "#ffffff",
        "fg": "#1f2933",
        "muted_fg": "#6b7280",
        "text_bg": "#ffffff",
        "text_fg": "#1f2933",
        "select_bg": "#4f46e5",
        "select_fg": "#ffffff",
        "hidden_fg": "#9ca3af",
        "entry_bg": "#ffffff",
        "accent": "#4f46e5",
    },
    "dark": {
        "bg": "#1e2028",
        "panel_bg": "#262933",
        "fg": "#e5e7eb",
        "muted_fg": "#9ca3af",
        "text_bg": "#20222b",
        "text_fg": "#e5e7eb",
        "select_bg": "#6366f1",
        "select_fg": "#ffffff",
        "hidden_fg": "#5b6272",
        "entry_bg": "#2d3039",
        "accent": "#818cf8",
    },
}


def fmt_duration(seconds):
    if seconds is None:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fmt_datetime(iso_str):
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %I:%M %p")
    except ValueError:
        return iso_str


def latest_summarization(detail):
    summs = detail.get("summarizations") or {}
    if not summs:
        return None
    return sorted(summs.values(), key=lambda s: s.get("updatedAt", ""), reverse=True)[0]


def render_mindmap(nodes, depth=0):
    lines = []
    for node in nodes or []:
        label = node.get("label") or node.get("text") or node.get("title") or ""
        lines.append("  " * depth + f"- {label}")
        children = node.get("children") or []
        lines.extend(render_mindmap(children, depth + 1))
    return lines


def force_redraw(window):
    # Windows/Tk sometimes leaves stale pixels on screen after a pure
    # style/config-driven recolor (no natural resize/expose event fires).
    # Nudging the window size by a pixel and back forces a real repaint.
    window.update_idletasks()
    w, h = window.winfo_width(), window.winfo_height()
    if w > 1 and h > 1:
        window.geometry(f"{w+1}x{h}")
        window.update_idletasks()
        window.geometry(f"{w}x{h}")


class SettingsDialog(tk.Toplevel):
    def __init__(self, parent, config, theme, on_save):
        super().__init__(parent)
        self.title("Settings")
        self.geometry("480x260")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.on_save = on_save

        pad = {"padx": 12, "pady": 6}

        ttk.Label(self, text="Pocket API Key", font=("Segoe UI", 9, "bold")).grid(
            row=0, column=0, sticky=tk.W, **pad
        )
        self.pocket_key_var = tk.StringVar(value=config.get("pocket_api_key", ""))
        ttk.Entry(self, textvariable=self.pocket_key_var, width=50, show="*").grid(
            row=1, column=0, columnspan=2, sticky=tk.W, padx=12
        )
        ttk.Label(
            self, text="From your Pocket app: Settings -> Developer -> API Keys", foreground=theme["muted_fg"]
        ).grid(row=2, column=0, columnspan=2, sticky=tk.W, padx=12)

        ttk.Label(self, text="Google Gemini API Key (optional, for AI breakdowns)", font=("Segoe UI", 9, "bold")).grid(
            row=3, column=0, sticky=tk.W, **pad
        )
        self.gemini_key_var = tk.StringVar(value=config.get("gemini_api_key", ""))
        ttk.Entry(self, textvariable=self.gemini_key_var, width=50, show="*").grid(
            row=4, column=0, columnspan=2, sticky=tk.W, padx=12
        )
        ttk.Label(
            self,
            text="From aistudio.google.com/apikey. Leave blank to disable AI breakdowns.",
            foreground=theme["muted_fg"],
        ).grid(row=5, column=0, columnspan=2, sticky=tk.W, padx=12)

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=6, column=0, columnspan=2, sticky=tk.E, padx=12, pady=16)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_frame, text="Save", command=self._save).pack(side=tk.RIGHT)

        force_redraw(self)

    def _save(self):
        pocket_key = self.pocket_key_var.get().strip()
        if not pocket_key:
            messagebox.showerror("Missing key", "Pocket API Key is required.", parent=self)
            return
        cfg = settings_store.load_config()
        cfg["pocket_api_key"] = pocket_key
        cfg["gemini_api_key"] = self.gemini_key_var.get().strip()
        settings_store.save_config(cfg)
        self.destroy()
        self.on_save(cfg)


CONTENT_TYPES = ["Summary", "Transcript", "Mind Map", "Notes", "Raw JSON"]
EXPORT_EXT_OPTIONS = {
    "Summary": [".md", ".txt"],
    "Transcript": [".txt", ".md"],
    "Mind Map": [".txt", ".md"],
    "Notes": [".txt", ".md"],
    "Raw JSON": [".json", ".txt"],
}

_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def sanitize_filename(name):
    cleaned = "".join(c for c in name if c not in _INVALID_FILENAME_CHARS).strip()
    return cleaned or "untitled"


def unique_path(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} ({n}){ext}"):
        n += 1
    return f"{root} ({n}){ext}"


class ExportDialog(tk.Toplevel):
    def __init__(self, parent, theme, default_content_key, default_title, get_content_cb, export_root):
        super().__init__(parent)
        self.title("Export")
        self.geometry("440x280")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.get_content_cb = get_content_cb
        self.export_root = export_root

        pad = {"padx": 12, "pady": 6}

        ttk.Label(self, text="Content", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky=tk.W, **pad)
        self.content_var = tk.StringVar(value=default_content_key)
        self.content_combo = ttk.Combobox(
            self, textvariable=self.content_var, values=CONTENT_TYPES, state="readonly", width=18
        )
        self.content_combo.grid(row=1, column=0, sticky=tk.W, padx=12)
        self.content_combo.bind("<<ComboboxSelected>>", self._on_content_change)

        ttk.Label(self, text="File Type", font=("Segoe UI", 9, "bold")).grid(row=0, column=1, sticky=tk.W, **pad)
        self.ext_var = tk.StringVar(value=EXPORT_EXT_OPTIONS[default_content_key][0])
        self.ext_combo = ttk.Combobox(
            self, textvariable=self.ext_var, values=EXPORT_EXT_OPTIONS[default_content_key], state="readonly", width=10
        )
        self.ext_combo.grid(row=1, column=1, sticky=tk.W, padx=12)

        ttk.Label(self, text="Title", font=("Segoe UI", 9, "bold")).grid(
            row=2, column=0, columnspan=2, sticky=tk.W, **pad
        )
        self.title_var = tk.StringVar(value=default_title)
        ttk.Entry(self, textvariable=self.title_var, width=48).grid(row=3, column=0, columnspan=2, sticky=tk.W, padx=12)

        self.preview_var = tk.StringVar()
        ttk.Label(self, textvariable=self.preview_var, foreground=theme["muted_fg"], wraplength=400).grid(
            row=4, column=0, columnspan=2, sticky=tk.W, padx=12, pady=(8, 0)
        )
        self.title_var.trace_add("write", lambda *_: self._update_preview())
        self.ext_var.trace_add("write", lambda *_: self._update_preview())
        self.content_var.trace_add("write", lambda *_: self._update_preview())
        self._update_preview()

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=6, column=0, columnspan=2, sticky=tk.E, padx=12, pady=16)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_frame, text="Export", command=self._do_export).pack(side=tk.RIGHT)

        force_redraw(self)

    def _on_content_change(self, _event=None):
        key = self.content_var.get()
        opts = EXPORT_EXT_OPTIONS[key]
        self.ext_combo.configure(values=opts)
        self.ext_var.set(opts[0])

    def _filename_for(self):
        date_str = datetime.now().strftime("%Y-%m-%d")
        return sanitize_filename(f"{date_str} - {self.title_var.get()}") + self.ext_var.get()

    def _update_preview(self):
        self.preview_var.set(f"Will save as: {self.content_var.get()}\\{self._filename_for()}")

    def _do_export(self):
        key = self.content_var.get()
        content = self.get_content_cb(key)
        if not content:
            messagebox.showinfo(
                "Nothing to export", f"No {key.lower()} content available for this recording.", parent=self
            )
            return
        folder = os.path.join(self.export_root, key)
        try:
            os.makedirs(folder, exist_ok=True)
            path = unique_path(os.path.join(folder, self._filename_for()))
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            messagebox.showerror("Export failed", str(e), parent=self)
            return
        self.destroy()
        try:
            os.startfile(folder)
        except OSError:
            pass
        messagebox.showinfo("Exported", f"Saved to:\n{path}")


DUMP_ALL_EXTENSIONS = {
    "Summary": ".md",
    "Transcript": ".txt",
    "Mind Map": ".txt",
    "Notes": ".txt",
    "Raw JSON": ".json",
}


class DumpAllDialog(tk.Toplevel):
    def __init__(self, parent, theme, default_title, get_content_cb, export_root):
        super().__init__(parent)
        self.title("Dump All")
        self.geometry("440x220")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.get_content_cb = get_content_cb
        self.export_root = export_root

        pad = {"padx": 12, "pady": 6}

        ttk.Label(
            self, text="Dumps Summary, Transcript, Mind Map, Notes, and Raw JSON\ninto one folder for this recording.",
            foreground=theme["muted_fg"],
        ).grid(row=0, column=0, sticky=tk.W, padx=12, pady=(12, 0))

        ttk.Label(self, text="Title", font=("Segoe UI", 9, "bold")).grid(row=1, column=0, sticky=tk.W, **pad)
        self.title_var = tk.StringVar(value=default_title)
        ttk.Entry(self, textvariable=self.title_var, width=48).grid(row=2, column=0, sticky=tk.W, padx=12)

        self.zip_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text="Also create a .zip archive", variable=self.zip_var).grid(
            row=3, column=0, sticky=tk.W, padx=12, pady=(10, 0)
        )

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=5, column=0, sticky=tk.E, padx=12, pady=16)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_frame, text="Dump All", command=self._do_dump).pack(side=tk.RIGHT)

        force_redraw(self)

    def _do_dump(self):
        title = sanitize_filename(self.title_var.get())
        date_str = datetime.now().strftime("%Y-%m-%d")
        folder_name = f"{date_str} - {title}"
        folder = unique_path(os.path.join(self.export_root, "All", folder_name))

        written = []
        skipped = []
        try:
            os.makedirs(folder, exist_ok=True)
            for key in CONTENT_TYPES:
                content = self.get_content_cb(key)
                if not content:
                    skipped.append(key)
                    continue
                path = os.path.join(folder, key + DUMP_ALL_EXTENSIONS[key])
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
                written.append(path)
        except OSError as e:
            messagebox.showerror("Dump failed", str(e), parent=self)
            return

        if not written:
            messagebox.showinfo("Nothing to dump", "No content is available for this recording yet.", parent=self)
            try:
                os.rmdir(folder)
            except OSError:
                pass
            return

        zip_path = None
        if self.zip_var.get():
            import zipfile

            zip_path = unique_path(os.path.join(self.export_root, "All", folder_name + ".zip"))
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for path in written:
                    zf.write(path, arcname=os.path.basename(path))

        self.destroy()
        try:
            os.startfile(os.path.dirname(zip_path) if zip_path else folder)
        except OSError:
            pass
        msg = f"Saved {len(written)} file(s) to:\n{folder}"
        if skipped:
            msg += f"\n\nSkipped (no content): {', '.join(skipped)}"
        if zip_path:
            msg += f"\n\nZip created:\n{zip_path}"
        messagebox.showinfo("Dumped", msg)


class PocketViewer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Desktop Viewer for Pocket")
        self.geometry("1300x720")
        try:
            self.iconbitmap(resource_path("app_icon.ico"))
        except tk.TclError:
            pass  # icon file missing or unsupported on this platform

        self.client = None
        self.recordings = []
        self.detail_cache = {}
        self.text_widgets = []
        self.result_queue = queue.Queue()

        self.config_data = settings_store.load_config()
        self.local_data = settings_store.load_data()
        self.hidden_ids = set(self.local_data.get("hidden", []))
        self.show_hidden_var = tk.BooleanVar(value=False)

        self.theme_name = self.config_data.get("theme", "light")

        self._build_menu()
        self._build_layout()
        self.apply_theme()
        self.after(100, self._poll_queue)

        if self.config_data.get("pocket_api_key"):
            self._init_client_and_load()
        else:
            self.status_var.set("No API key set — click Settings to get started")

    # ---------- menu / settings ----------

    def _build_menu(self):
        menubar = tk.Menu(self)
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Settings...", command=self._open_settings)
        file_menu.add_separator()
        file_menu.add_command(label="Export...", command=self._open_export)
        file_menu.add_command(label="Dump All...", command=self._open_dump_all)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        view_menu = tk.Menu(menubar, tearoff=0)
        view_menu.add_command(label="Toggle Dark/Light Theme", command=self._toggle_theme)
        view_menu.add_checkbutton(
            label="Show Hidden Recordings", variable=self.show_hidden_var, command=self._apply_filter
        )
        menubar.add_cascade(label="View", menu=view_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="About", command=self._show_about)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.config(menu=menubar)

    def _show_about(self):
        messagebox.showinfo(
            "About Desktop Viewer for Pocket",
            f"Desktop Viewer for Pocket\nVersion {APP_VERSION}\n\n"
            "An unofficial, third-party viewer for your own Pocket AI recordings.\n"
            "Not affiliated with or endorsed by Pocket AI.",
        )

    def _open_settings(self):
        SettingsDialog(self, self.config_data, THEMES[self.theme_name], self._on_settings_saved)

    def _on_settings_saved(self, cfg):
        self.config_data = cfg
        self._init_client_and_load()

    # ---------- export / dump all ----------

    @staticmethod
    def export_root():
        root = os.path.join(os.path.expanduser("~"), "Documents", "Desktop Viewer for Pocket Exports")
        os.makedirs(root, exist_ok=True)
        return root

    def _default_export_title(self):
        recording_id = self._current_recording_id()
        rec = next((r for r in self.recordings if r["id"] == recording_id), None)
        return (rec.get("title") if rec else None) or "Untitled"

    def _get_export_content(self, content_key):
        if content_key == "Summary":
            return self.summary_text.get("1.0", tk.END).strip()
        elif content_key == "Transcript":
            return self.transcript_text.get("1.0", tk.END).strip()
        elif content_key == "Mind Map":
            return self.mindmap_text.get("1.0", tk.END).strip()
        elif content_key == "Notes":
            tags = self.tags_var.get().strip()
            body = self.notes_text.get("1.0", tk.END).strip()
            return (f"Tags: {tags}\n\n" if tags else "") + body
        elif content_key == "Raw JSON":
            return self.raw_text.get("1.0", tk.END).strip()
        return ""

    def _open_export(self):
        if not self._current_recording_id():
            messagebox.showinfo("No selection", "Select a recording first.")
            return
        tab_index = self.notebook.index(self.notebook.select())
        default_key = CONTENT_TYPES[tab_index] if tab_index < len(CONTENT_TYPES) else CONTENT_TYPES[0]
        ExportDialog(
            self, THEMES[self.theme_name], default_key, self._default_export_title(),
            self._get_export_content, self.export_root(),
        )

    def _open_dump_all(self):
        if not self._current_recording_id():
            messagebox.showinfo("No selection", "Select a recording first.")
            return
        DumpAllDialog(
            self, THEMES[self.theme_name], self._default_export_title(),
            self._get_export_content, self.export_root(),
        )

    # ---------- theme ----------

    def _toggle_theme(self):
        self.theme_name = "dark" if self.theme_name == "light" else "light"
        self.config_data["theme"] = self.theme_name
        settings_store.save_config(self.config_data)
        self.apply_theme()

    def apply_theme(self):
        c = THEMES[self.theme_name]
        style = ttk.Style(self)
        style.theme_use("clam")

        self.configure(bg=c["bg"])
        style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["entry_bg"])
        style.configure("TFrame", background=c["bg"])
        style.configure("TLabel", background=c["bg"], foreground=c["fg"])
        style.configure("TButton", background=c["panel_bg"], foreground=c["fg"])
        style.map("TButton", background=[("active", c["accent"])])
        style.configure("TEntry", fieldbackground=c["entry_bg"], foreground=c["fg"])
        style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"])
        style.configure("TCombobox", fieldbackground=c["entry_bg"], background=c["panel_bg"], foreground=c["fg"])
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", c["entry_bg"])],
            foreground=[("readonly", c["fg"])],
            selectbackground=[("readonly", c["entry_bg"])],
            selectforeground=[("readonly", c["fg"])],
        )
        self.option_add("*TCombobox*Listbox.background", c["entry_bg"])
        self.option_add("*TCombobox*Listbox.foreground", c["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", c["select_bg"])
        self.option_add("*TCombobox*Listbox.selectForeground", c["select_fg"])
        style.configure(
            "Treeview",
            background=c["panel_bg"],
            fieldbackground=c["panel_bg"],
            foreground=c["fg"],
        )
        style.map("Treeview", background=[("selected", c["select_bg"])], foreground=[("selected", c["select_fg"])])
        style.configure("Treeview.Heading", background=c["bg"], foreground=c["fg"])
        style.configure("TNotebook", background=c["bg"])
        style.configure("TNotebook.Tab", background=c["bg"], foreground=c["fg"])
        style.map("TNotebook.Tab", background=[("selected", c["panel_bg"])])
        style.configure("TPanedwindow", background=c["bg"])

        self.tree.tag_configure("hidden", foreground=c["hidden_fg"])

        for widget in self.text_widgets:
            widget.configure(
                bg=c["text_bg"],
                fg=c["text_fg"],
                insertbackground=c["text_fg"],
                selectbackground=c["select_bg"],
                selectforeground=c["select_fg"],
            )

        force_redraw(self)

    # ---------- UI construction ----------

    def _build_layout(self):
        toolbar = ttk.Frame(self, padding=6)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        ttk.Label(toolbar, text="Search:").pack(side=tk.LEFT)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(toolbar, textvariable=self.search_var, width=30).pack(side=tk.LEFT, padx=(4, 12))

        ttk.Button(toolbar, text="Refresh", command=self._init_client_and_load).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="Settings", command=self._open_settings).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(toolbar, text="Theme", command=self._toggle_theme).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(toolbar, text="Export...", command=self._open_export).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(toolbar, text="Dump All...", command=self._open_dump_all).pack(side=tk.LEFT, padx=(6, 0))

        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(toolbar, textvariable=self.status_var).pack(side=tk.RIGHT)

        paned = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Left: recording list
        list_frame = ttk.Frame(paned)
        columns = ("date", "title", "duration", "tags")
        self.tree = ttk.Treeview(list_frame, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("date", text="Date")
        self.tree.heading("title", text="Title")
        self.tree.heading("duration", text="Length")
        self.tree.heading("tags", text="Tags")
        self.tree.column("date", width=130, anchor=tk.W)
        self.tree.column("title", width=250, anchor=tk.W)
        self.tree.column("duration", width=70, anchor=tk.CENTER)
        self.tree.column("tags", width=110, anchor=tk.W)
        vsb = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        paned.add(list_frame, weight=1)

        # Right: detail tabs
        detail_frame = ttk.Frame(paned)
        self.header_var = tk.StringVar(value="Select a recording")
        header = ttk.Label(detail_frame, textvariable=self.header_var, font=("Segoe UI", 12, "bold"))
        header.pack(anchor=tk.W, padx=8, pady=(8, 4))

        self.notebook = ttk.Notebook(detail_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        self.summary_text = self._make_summary_tab("Summary")
        self.transcript_text = self._make_text_tab("Transcript")
        self.mindmap_text = self._make_text_tab("Mind Map")
        self._make_notes_tab("Notes")
        self.raw_text = self._make_text_tab("Raw JSON")

        paned.add(detail_frame, weight=2)

    def _make_text_tab(self, name):
        frame = ttk.Frame(self.notebook)
        text = tk.Text(frame, wrap=tk.WORD, font=("Segoe UI", 10), relief=tk.FLAT, borderwidth=0)
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=vsb.set, state=tk.DISABLED)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.notebook.add(frame, text=name)
        self.text_widgets.append(text)
        return text

    def _make_summary_tab(self, name):
        frame = ttk.Frame(self.notebook)
        btn_bar = ttk.Frame(frame)
        btn_bar.pack(side=tk.TOP, fill=tk.X, pady=(4, 0))
        ttk.Button(btn_bar, text="Break Down Further (AI)", command=self._on_breakdown_click).pack(
            side=tk.LEFT, padx=4
        )

        text = tk.Text(frame, wrap=tk.WORD, font=("Segoe UI", 10), relief=tk.FLAT, borderwidth=0)
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=vsb.set, state=tk.DISABLED)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.notebook.add(frame, text=name)
        self.text_widgets.append(text)
        return text

    def _make_notes_tab(self, name):
        frame = ttk.Frame(self.notebook)

        ttk.Label(frame, text="Tags (comma separated):").pack(anchor=tk.W, padx=4, pady=(6, 0))
        self.tags_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.tags_var).pack(fill=tk.X, padx=4)

        ttk.Label(frame, text="Notes:").pack(anchor=tk.W, padx=4, pady=(8, 0))
        text_frame = ttk.Frame(frame)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=4)
        self.notes_text = tk.Text(text_frame, wrap=tk.WORD, font=("Segoe UI", 10), relief=tk.FLAT, borderwidth=0)
        vsb = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.notes_text.yview)
        self.notes_text.configure(yscrollcommand=vsb.set)
        self.notes_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.text_widgets.append(self.notes_text)

        bottom = ttk.Frame(frame)
        bottom.pack(fill=tk.X, padx=4, pady=6)
        ttk.Button(bottom, text="Save Note", command=self._save_note).pack(side=tk.LEFT)
        self.note_status_var = tk.StringVar(value="")
        ttk.Label(bottom, textvariable=self.note_status_var, foreground="#888").pack(side=tk.LEFT, padx=8)

        self.notebook.add(frame, text=name)
        return frame

    @staticmethod
    def _set_text(widget, content):
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, content or "(none)")
        widget.configure(state=tk.DISABLED)

    # ---------- hide/archive ----------

    def _on_right_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        self.tree.selection_set(row_id)
        menu = tk.Menu(self, tearoff=0)
        if row_id in self.hidden_ids:
            menu.add_command(label="Unhide", command=lambda: self._set_hidden(row_id, False))
        else:
            menu.add_command(label="Hide", command=lambda: self._set_hidden(row_id, True))
        menu.tk_popup(event.x_root, event.y_root)

    def _set_hidden(self, recording_id, hidden):
        if hidden:
            self.hidden_ids.add(recording_id)
        else:
            self.hidden_ids.discard(recording_id)
        self.local_data["hidden"] = sorted(self.hidden_ids)
        settings_store.save_data(self.local_data)
        self._apply_filter()

    # ---------- notes ----------

    def _current_recording_id(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _load_note_fields(self, recording_id):
        note = self.local_data.get("notes", {}).get(recording_id, {})
        self.tags_var.set(", ".join(note.get("tags", [])))
        self.notes_text.configure(state=tk.NORMAL)
        self.notes_text.delete("1.0", tk.END)
        self.notes_text.insert(tk.END, note.get("note", ""))
        self.note_status_var.set("")

    def _save_note(self):
        recording_id = self._current_recording_id()
        if not recording_id:
            return
        tags = [t.strip() for t in self.tags_var.get().split(",") if t.strip()]
        note_body = self.notes_text.get("1.0", tk.END).strip()
        notes = self.local_data.setdefault("notes", {})
        if not tags and not note_body:
            notes.pop(recording_id, None)
        else:
            notes[recording_id] = {"note": note_body, "tags": tags}
        settings_store.save_data(self.local_data)
        self.note_status_var.set("Saved.")
        self._apply_filter()  # tags may now match/unmatch search

    # ---------- data loading ----------

    def _init_client_and_load(self):
        api_key = self.config_data.get("pocket_api_key")
        if not api_key:
            self.status_var.set("No API key")
            return
        self.client = PocketClient(api_key)
        self.status_var.set("Loading recordings...")
        threading.Thread(target=self._load_recordings_worker, daemon=True).start()

    def _load_recordings_worker(self):
        try:
            items = self.client.list_all_recordings(
                progress_cb=lambda got, total: self.result_queue.put(("progress", got, total))
            )
            self.result_queue.put(("list_done", items))
        except PocketAPIError as e:
            self.result_queue.put(("error", str(e)))

    def _on_select(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        recording_id = sel[0]
        rec = next((r for r in self.recordings if r["id"] == recording_id), None)
        if rec is None:
            return
        self.header_var.set(f"{rec.get('title') or '(untitled)'}  —  {fmt_datetime(rec.get('recording_at'))}")
        self._load_note_fields(recording_id)

        if recording_id in self.detail_cache:
            self._render_detail(self.detail_cache[recording_id])
            return

        for w in (self.summary_text, self.transcript_text, self.mindmap_text, self.raw_text):
            self._set_text(w, "Loading...")
        self.status_var.set("Fetching recording detail...")
        threading.Thread(target=self._load_detail_worker, args=(recording_id,), daemon=True).start()

    def _load_detail_worker(self, recording_id):
        try:
            detail = self.client.get_recording(recording_id)
            self.detail_cache[recording_id] = detail
            self.result_queue.put(("detail_done", recording_id, detail))
        except PocketAPIError as e:
            self.result_queue.put(("error", str(e)))

    # ---------- AI breakdown ----------

    def _on_breakdown_click(self):
        recording_id = self._current_recording_id()
        if not recording_id:
            messagebox.showinfo("No selection", "Select a recording first.")
            return
        gemini_key = self.config_data.get("gemini_api_key")
        if not gemini_key:
            messagebox.showinfo(
                "Gemini key needed",
                "Add a Google Gemini API key in Settings to use AI breakdowns.",
            )
            return
        detail = self.detail_cache.get(recording_id)
        if not detail:
            messagebox.showinfo("Still loading", "Wait for the recording detail to finish loading.")
            return
        summ = latest_summarization(detail)
        content = None
        if summ and summ.get("processingStatus") == "completed":
            content = (summ.get("v2") or {}).get("summary", {}).get("markdown", "")
        if not content:
            content = (detail.get("transcript") or {}).get("text", "")
        if not content:
            messagebox.showinfo("Nothing to break down", "This recording has no summary or transcript yet.")
            return

        model = self.config_data.get("gemini_model") or "gemini-flash-latest"
        self.status_var.set("Requesting AI breakdown...")
        threading.Thread(
            target=self._breakdown_worker, args=(recording_id, gemini_key, model, content), daemon=True
        ).start()

    def _breakdown_worker(self, recording_id, api_key, model, content):
        try:
            result = breakdown_summary(api_key, model, content)
            self.result_queue.put(("breakdown_done", recording_id, result))
        except GeminiAPIError as e:
            self.result_queue.put(("error", str(e)))

    # ---------- queue polling (keeps all Tk calls on main thread) ----------

    def _poll_queue(self):
        try:
            while True:
                msg = self.result_queue.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, got, total = msg
                    self.status_var.set(f"Loading recordings... {got}/{total}")
                elif kind == "list_done":
                    _, items = msg
                    self.recordings = items
                    self._apply_filter()
                    self.status_var.set(f"{len(items)} recordings loaded")
                elif kind == "detail_done":
                    _, recording_id, detail = msg
                    sel = self.tree.selection()
                    if sel and sel[0] == recording_id:
                        self._render_detail(detail)
                    self.status_var.set("Ready")
                elif kind == "breakdown_done":
                    _, recording_id, result = msg
                    sel = self.tree.selection()
                    if sel and sel[0] == recording_id:
                        self.summary_text.configure(state=tk.NORMAL)
                        marker_index = self.summary_text.index(tk.END)
                        self.summary_text.insert(tk.END, "\n\n----- AI Breakdown -----\n\n" + result)
                        self.summary_text.configure(state=tk.DISABLED)
                        self.summary_text.see(marker_index)
                    self.status_var.set("AI breakdown added below in the Summary tab")
                elif kind == "error":
                    _, err = msg
                    self.status_var.set("Error")
                    messagebox.showerror("Error", err)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    # ---------- list rendering / filtering ----------

    def _apply_filter(self):
        needle = self.search_var.get().strip().lower()
        show_hidden = self.show_hidden_var.get()
        self.tree.delete(*self.tree.get_children())
        notes = self.local_data.get("notes", {})
        for rec in self.recordings:
            rec_id = rec["id"]
            is_hidden = rec_id in self.hidden_ids
            if is_hidden and not show_hidden:
                continue
            if needle:
                title = (rec.get("title") or "").lower()
                tags = " ".join(notes.get(rec_id, {}).get("tags", [])).lower()
                note_body = notes.get(rec_id, {}).get("note", "").lower()
                if needle not in title and needle not in tags and needle not in note_body:
                    continue
            self.tree.insert(
                "",
                tk.END,
                iid=rec_id,
                values=(
                    fmt_datetime(rec.get("recording_at")),
                    rec.get("title") or "(untitled)",
                    fmt_duration(rec.get("duration")),
                    ", ".join(rec.get("tags") or []),
                ),
                tags=("hidden",) if is_hidden else (),
            )

    def _render_detail(self, detail):
        summ = latest_summarization(detail)
        if summ and summ.get("processingStatus") == "completed":
            markdown = (summ.get("v2") or {}).get("summary", {}).get("markdown", "")
            self._set_text(self.summary_text, markdown or "(summary generated but empty)")
            mindmap_nodes = (summ.get("v2") or {}).get("mindMap", {}).get("nodes", [])
            self._set_text(self.mindmap_text, "\n".join(render_mindmap(mindmap_nodes)))
        else:
            status = summ.get("processingStatus") if summ else "not started"
            self._set_text(self.summary_text, f"(no summary yet — status: {status})")
            self._set_text(self.mindmap_text, "(no mind map yet)")

        transcript = detail.get("transcript") or {}
        self._set_text(self.transcript_text, transcript.get("text") or "(no transcript)")

        self._set_text(self.raw_text, json.dumps(detail, indent=2))


if __name__ == "__main__":
    app = PocketViewer()
    app.mainloop()
