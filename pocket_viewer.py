"""Desktop Viewer for Pocket — an unofficial, third-party viewer for your own
Pocket AI recordings: summaries, mind maps, full transcripts, local
notes/tags, and AI-generated breakdowns, all pulled live from the Pocket
API. API keys are entered via Settings and stored per-user, never bundled
into the app. Not affiliated with or endorsed by Pocket AI.

Run: python pocket_viewer.py
"""
import copy
import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta
from tkinter import filedialog, font as tkfont, messagebox, ttk

import applog
import content
import library_export
import markdown_view
import settings_store
import single_instance
from content import sanitize_filename, unique_path
from detail_cache import DetailCache
import llm_client
from pocket_client import PocketAPIError, PocketClient
from sync_client import SyncClient, SyncError, merge_records

MIN_FONT_SIZE, MAX_FONT_SIZE = 8, 18
ALL_TAGS = "All tags"
PERIODS = ("Any time", "Last 7 days", "Last 30 days", "Last 90 days", "This year")
PERIOD_DAYS = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}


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

# Palette taken from play.crownsworn.games: a violet-black ground, thin
# bordered cards, gold serif display type and one purple action colour. Both
# themes expose the same keys, so apply_theme and the markdown renderer never
# have to special-case one of them.
THEMES = {
    "dark": {
        "bg": "#0d0b14",
        "panel_bg": "#161226",
        "panel_alt": "#1c1829",
        "border": "#2a2340",
        "fg": "#ece6f7",
        "muted_fg": "#9a93b5",
        "text_bg": "#100d1a",
        "text_fg": "#e9e3f6",
        "select_bg": "#2b2450",
        "select_fg": "#f6f1ff",
        "hidden_fg": "#6a6382",
        "entry_bg": "#141020",
        "gold": "#f2c35b",
        "gold_hover": "#ffd67f",
        "gold_text": "#141020",
        "accent": "#7b6ef0",
        "accent_hover": "#8f84ff",
        "code_bg": "#1b1628",
        "rule": "#2f2748",
    },
    "light": {
        "bg": "#f5f0e6",
        "panel_bg": "#fffdf8",
        "panel_alt": "#f0e8d9",
        "border": "#ded3bf",
        "fg": "#2a2433",
        "muted_fg": "#7b7188",
        "text_bg": "#fffefb",
        "text_fg": "#2a2433",
        "select_bg": "#efe0bd",
        "select_fg": "#2a2433",
        "hidden_fg": "#aaa093",
        "entry_bg": "#fffefb",
        "gold": "#9a6f1c",
        "gold_hover": "#7d5a15",
        "gold_text": "#fffdf8",
        "accent": "#5346b8",
        "accent_hover": "#42359f",
        "code_bg": "#f4edde",
        "rule": "#ded3bf",
    },
}

DEFAULT_FONTS = {"sans": "Segoe UI", "serif": "Georgia", "mono": "Consolas", "size": 10}


def pick_fonts(root):
    """Use the reference site's typefaces where the machine has them, then the
    usual stand-ins; Tk substitutes a missing family, so this never fails."""
    available = set(tkfont.families(root))

    def pick(candidates):
        for name in candidates:
            if name in available:
                return name
        return candidates[-1]

    return {
        "sans": pick(("Inter", "Segoe UI", "Helvetica Neue", "Noto Sans", "Arial")),
        "serif": pick(("Cinzel", "Georgia", "Palatino Linotype", "Constantia", "Times New Roman")),
        "mono": pick(("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")),
        "size": 10,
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


PROVIDER_ORDER = list(llm_client.PROVIDERS)
PROVIDER_LABELS = [llm_client.PROVIDERS[name]["label"] for name in PROVIDER_ORDER]
EFFORT_LABELS = [spec["label"] for spec in llm_client.EFFORTS.values()]
EFFORT_BY_LABEL = {spec["label"]: name for name, spec in llm_client.EFFORTS.items()}


def effort_label(value):
    """Accept either a stored effort key ('balanced') or its label."""
    value = str(value or "").strip()
    if value in llm_client.EFFORTS:
        return llm_client.EFFORTS[value]["label"]
    if value in EFFORT_BY_LABEL:
        return value
    return llm_client.EFFORTS[llm_client.DEFAULT_EFFORT]["label"]


class SettingsDialog(tk.Toplevel):
    """Connection settings plus the AI provider, model, effort and key.

    Split over two tabs so the dialog still fits on a laptop screen: the AI
    side gained a provider picker, an editable model field, effort, a key per
    provider and the local-server address.
    """

    def __init__(self, parent, config, theme, on_save):
        super().__init__(parent)
        self.title("Settings")
        self.geometry("680x560")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.on_save = on_save
        self.theme = theme
        self.config_data = dict(config)

        # Keys are kept per provider in memory, so switching the picker back
        # and forth doesn't lose what was typed.
        self._provider_keys = {
            name: str(config.get(llm_client.key_field(name)) or "") for name in PROVIDER_ORDER
        }
        saved_provider = str(config.get("llm_provider") or "gemini").strip().lower()
        if saved_provider not in llm_client.PROVIDERS:
            saved_provider = "gemini"
        self._provider = saved_provider
        self._provider_models = {}
        for name in PROVIDER_ORDER:
            if name == saved_provider:
                self._provider_models[name] = str(
                    config.get("llm_model") or config.get("gemini_model") or ""
                ).strip()
            else:
                self._provider_models[name] = ""
        # Base URLs are kept per provider too, so the local server address and
        # a bring-your-own provider's address don't overwrite each other.
        self._provider_bases = {
            name: str(config.get(spec["base_field"]) or "").strip()
            for name, spec in llm_client.PROVIDERS.items()
            if spec.get("editable_base")
        }

        notebook = ttk.Notebook(self)
        notebook.pack(fill=tk.BOTH, expand=True, padx=12, pady=(12, 0))
        connection = ttk.Frame(notebook, padding=10)
        ai = ttk.Frame(notebook, padding=10)
        notebook.add(connection, text="Connection")
        notebook.add(ai, text="AI Breakdown")
        self._build_connection(connection, config)
        self._build_ai(ai, config)

        self.test_var = tk.StringVar(value="")
        footer = ttk.Frame(self)
        footer.pack(fill=tk.X, padx=12, pady=10)
        ttk.Label(
            footer,
            textvariable=self.test_var,
            foreground=theme["muted_fg"],
            wraplength=360,
            justify=tk.LEFT,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(footer, text="Save", style="Gold.TButton", command=self._save).pack(side=tk.RIGHT)

        self._show_provider(self._provider)
        force_redraw(self)

    # ---------- layout ----------

    def _build_connection(self, frame, config):
        pad = {"pady": 6}
        ttk.Label(frame, text="Pocket API Key", font=("Segoe UI", 9, "bold")).grid(
            row=0, column=0, sticky=tk.W, **pad
        )
        self.pocket_key_var = tk.StringVar(value=config.get("pocket_api_key", ""))
        ttk.Entry(frame, textvariable=self.pocket_key_var, width=56, show="*").grid(
            row=1, column=0, sticky=tk.W
        )
        ttk.Label(
            frame,
            text="Pocket app -> Settings -> Developer -> API Keys",
            foreground=self.theme["muted_fg"],
        ).grid(row=2, column=0, sticky=tk.W, pady=(2, 10))

        ttk.Label(
            frame, text="Sync Server URL (optional, your own server)", font=("Segoe UI", 9, "bold")
        ).grid(row=3, column=0, sticky=tk.W, **pad)
        self.sync_url_var = tk.StringVar(value=config.get("sync_url", ""))
        ttk.Entry(frame, textvariable=self.sync_url_var, width=56).grid(row=4, column=0, sticky=tk.W)
        ttk.Label(
            frame,
            text="e.g. https://pocket-sync.example.com - leave blank to keep everything on this device.",
            foreground=self.theme["muted_fg"],
            wraplength=540,
        ).grid(row=5, column=0, sticky=tk.W, pady=(2, 10))

        ttk.Label(frame, text="Sync Token", font=("Segoe UI", 9, "bold")).grid(
            row=6, column=0, sticky=tk.W, **pad
        )
        self.sync_token_var = tk.StringVar(value=config.get("sync_token", ""))
        ttk.Entry(frame, textvariable=self.sync_token_var, width=56, show="*").grid(
            row=7, column=0, sticky=tk.W
        )
        ttk.Label(
            frame,
            text="The server's SYNC_TOKEN. Notes, tags and breakdowns sync; your API keys never do.",
            foreground=self.theme["muted_fg"],
            wraplength=540,
        ).grid(row=8, column=0, sticky=tk.W, pady=(2, 10))

        ttk.Button(frame, text="Test Pocket key", command=self._test_pocket).grid(
            row=9, column=0, sticky=tk.W, pady=(4, 0)
        )

    def _build_ai(self, frame, config):
        pad = {"pady": 6}
        ttk.Label(frame, text="Provider", font=("Segoe UI", 9, "bold")).grid(
            row=0, column=0, sticky=tk.W, **pad
        )
        self.provider_var = tk.StringVar(value=llm_client.PROVIDERS[self._provider]["label"])
        self.provider_combo = ttk.Combobox(
            frame, textvariable=self.provider_var, values=PROVIDER_LABELS, state="readonly", width=30
        )
        self.provider_combo.grid(row=0, column=1, sticky=tk.W, padx=(10, 0), **pad)
        self.provider_combo.bind("<<ComboboxSelected>>", self._on_provider_change)

        ttk.Label(frame, text="Effort", font=("Segoe UI", 9, "bold")).grid(
            row=0, column=2, sticky=tk.W, padx=(20, 0), **pad
        )
        self.effort_var = tk.StringVar(value=effort_label(config.get("llm_effort")))
        ttk.Combobox(
            frame, textvariable=self.effort_var, values=EFFORT_LABELS, state="readonly", width=12
        ).grid(row=0, column=3, sticky=tk.W, padx=(10, 0), **pad)

        self.key_label_var = tk.StringVar()
        ttk.Label(frame, textvariable=self.key_label_var, font=("Segoe UI", 9, "bold")).grid(
            row=1, column=0, columnspan=2, sticky=tk.W, **pad
        )
        self.llm_key_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.llm_key_var, width=56, show="*").grid(
            row=2, column=0, columnspan=4, sticky=tk.W
        )
        self.provider_hint_var = tk.StringVar()
        ttk.Label(
            frame,
            textvariable=self.provider_hint_var,
            foreground=self.theme["muted_fg"],
            wraplength=540,
            justify=tk.LEFT,
        ).grid(row=3, column=0, columnspan=4, sticky=tk.W, pady=(2, 10))

        ttk.Label(frame, text="Model", font=("Segoe UI", 9, "bold")).grid(
            row=4, column=0, columnspan=2, sticky=tk.W, **pad
        )
        # Editable on purpose: provider model names change faster than releases.
        self.model_combo = ttk.Combobox(frame, width=42)
        self.model_combo.grid(row=5, column=0, columnspan=3, sticky=tk.W)

        self.local_frame = ttk.Frame(frame)
        self.local_frame.grid(row=6, column=0, columnspan=4, sticky=tk.W)
        self.base_label_var = tk.StringVar()
        ttk.Label(
            self.local_frame,
            textvariable=self.base_label_var,
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, sticky=tk.W, pady=(10, 4))
        self.base_url_var = tk.StringVar()
        ttk.Entry(self.local_frame, textvariable=self.base_url_var, width=56).grid(
            row=1, column=0, sticky=tk.W
        )
        self.base_hint_var = tk.StringVar()
        ttk.Label(
            self.local_frame,
            textvariable=self.base_hint_var,
            foreground=self.theme["muted_fg"],
            wraplength=540,
            justify=tk.LEFT,
        ).grid(row=2, column=0, sticky=tk.W, pady=(2, 0))

        ttk.Separator(frame).grid(row=7, column=0, columnspan=4, sticky="ew", pady=12)
        ttk.Label(
            frame,
            text=(
                "Every request automatically carries strict output rules (three bold sections, "
                "bullets only, no preamble, no invented content) plus the effort instruction, so the "
                "breakdown lands in the Summary tab unchanged. Local servers also get the rules in "
                "the prompt itself, in case their chat template ignores system messages."
            ),
            foreground=self.theme["muted_fg"],
            wraplength=540,
            justify=tk.LEFT,
        ).grid(row=8, column=0, columnspan=4, sticky=tk.W)
        ttk.Button(frame, text="Test AI connection", command=self._test_ai).grid(
            row=9, column=0, columnspan=2, sticky=tk.W, pady=(10, 0)
        )

    # ---------- provider state ----------

    def _store_provider_fields(self):
        self._provider_keys[self._provider] = self.llm_key_var.get().strip()
        self._provider_models[self._provider] = self.model_combo.get().strip()
        spec = llm_client.PROVIDERS[self._provider]
        if spec.get("editable_base"):
            self._provider_bases[self._provider] = self.base_url_var.get().strip()

    def _show_provider(self, provider):
        spec = llm_client.PROVIDERS[provider]
        self._provider = provider
        self.provider_var.set(spec["label"])
        self.llm_key_var.set(self._provider_keys.get(provider, ""))
        self.model_combo.configure(values=list(spec["models"]))
        self.model_combo.set(self._provider_models.get(provider) or spec["default_model"])
        self.key_label_var.set(spec["key_label"])
        self.provider_hint_var.set(spec["key_hint"])
        if spec["editable_base"]:
            self.base_label_var.set(spec["base_label"])
            self.base_hint_var.set(spec["base_hint"])
            self.base_url_var.set(self._provider_bases.get(provider, ""))
            self.local_frame.grid()
        else:
            self.local_frame.grid_remove()

    def _on_provider_change(self, _event=None):
        index = self.provider_combo.current()
        if not 0 <= index < len(PROVIDER_ORDER):
            return
        self._store_provider_fields()
        self.test_var.set("")
        self._show_provider(PROVIDER_ORDER[index])

    def _form_config(self):
        self._store_provider_fields()
        cfg = dict(self.config_data)
        cfg["llm_provider"] = self._provider
        cfg["llm_model"] = self.model_combo.get().strip()
        cfg["llm_effort"] = EFFORT_BY_LABEL.get(
            self.effort_var.get().strip(), llm_client.DEFAULT_EFFORT
        )
        for name, spec in llm_client.PROVIDERS.items():
            if spec.get("editable_base"):
                cfg[spec["base_field"]] = self._provider_bases.get(name, "")
        for provider in PROVIDER_ORDER:
            cfg[llm_client.key_field(provider)] = self._provider_keys.get(provider, "")
        return cfg

    # ---------- validation ----------

    def _post(self, callback):
        try:
            self.after(0, callback)
        except (tk.TclError, RuntimeError):
            pass  # dialog closed, or Tk is shutting down, while the check ran

    def _test_pocket(self):
        key = self.pocket_key_var.get().strip()
        if not key:
            self.test_var.set("Enter a Pocket API key first.")
            return
        self.test_var.set("Testing Pocket key...")
        threading.Thread(target=self._test_pocket_worker, args=(key,), daemon=True).start()

    def _test_pocket_worker(self, key):
        try:
            PocketClient(key).ping()
            message = "Pocket key OK"
        except Exception as exc:
            message = f"Pocket: {exc}"
        self._post(lambda: self.test_var.set(message))

    def _test_ai(self):
        cfg = self._form_config()
        self.test_var.set("Testing AI connection...")
        threading.Thread(target=self._test_ai_worker, args=(cfg,), daemon=True).start()

    def _test_ai_worker(self, cfg):
        try:
            message, models = llm_client.check(cfg)
        except llm_client.LLMError as exc:
            self._post(lambda: self.test_var.set(str(exc)))
            return
        except Exception as exc:  # never leave "Testing..." on screen
            self._post(lambda: self.test_var.set(f"AI: {exc}"))
            return

        def apply():
            self.test_var.set(message)
            if models:
                # The provider's real list beats our suggestions and makes a
                # stale model name (a common cause of errors) easy to fix.
                current = self.model_combo.get().strip() or models[0]
                self.model_combo.configure(values=models)
                self.model_combo.set(current)

        self._post(apply)

    # ---------- save ----------

    def _save(self):
        pocket_key = self.pocket_key_var.get().strip()
        if not pocket_key:
            messagebox.showerror("Missing key", "Pocket API Key is required.", parent=self)
            return
        cfg = self._form_config()
        spec = llm_client.PROVIDERS.get(cfg["llm_provider"]) or {}
        if spec.get("editable_base"):
            if spec.get("base_required") and not cfg.get(spec["base_field"]):
                messagebox.showerror(
                    "Address needed",
                    "Enter the provider's base URL, for example https://openrouter.ai/api/v1.\n"
                    "Use Test AI connection to check it before saving.",
                    parent=self,
                )
                return
            if not cfg["llm_model"]:
                messagebox.showerror(
                    "Model needed",
                    "Enter the exact model your provider or server expects, for example "
                    "llama3.1:8b.\nUse Test AI connection to see what it lists.",
                    parent=self,
                )
                return
        cfg["pocket_api_key"] = pocket_key
        cfg["sync_url"] = self.sync_url_var.get().strip().rstrip("/")
        cfg["sync_token"] = self.sync_token_var.get().strip()
        if cfg["llm_provider"] == "gemini":
            # Keep the pre-provider field coherent for older configs.
            cfg["gemini_model"] = cfg["llm_model"] or cfg.get("gemini_model") or ""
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


class TagManagerDialog(tk.Toplevel):
    def __init__(self, parent, theme, tags, on_rename):
        super().__init__(parent)
        self.title("Tags")
        self.geometry("460x420")
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.tags = list(tags.keys())
        self.counts = tags
        self.on_rename = on_rename

        ttk.Label(
            self,
            text="Rename or merge a tag - the change is applied to every recording that uses it.",
            foreground=theme["muted_fg"],
            wraplength=420,
        ).pack(anchor=tk.W, padx=12, pady=(12, 6))

        self.listbox = tk.Listbox(
            self,
            bg=theme["panel_bg"],
            fg=theme["fg"],
            selectbackground=theme["select_bg"],
            selectforeground=theme["select_fg"],
            exportselection=False,
            relief=tk.FLAT,
            height=12,
        )
        self.listbox.pack(fill=tk.BOTH, expand=True, padx=12)
        for tag in self.tags:
            self.listbox.insert(tk.END, f"{tag}  ({self.counts[tag]})")

        ttk.Label(self, text="New name").pack(anchor=tk.W, padx=12, pady=(10, 0))
        self.new_var = tk.StringVar()
        ttk.Entry(self, textvariable=self.new_var, width=40).pack(anchor=tk.W, padx=12)
        ttk.Label(self, text="Leave blank to delete the tag.", foreground=theme["muted_fg"]).pack(
            anchor=tk.W, padx=12
        )

        buttons = ttk.Frame(self)
        buttons.pack(fill=tk.X, padx=12, pady=12)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Apply", command=self._apply).pack(side=tk.RIGHT, padx=(0, 6))

        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        force_redraw(self)

    def _on_select(self, _event=None):
        selection = self.listbox.curselection()
        if selection:
            self.new_var.set(self.tags[selection[0]])

    def _apply(self):
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("Select a tag", "Pick a tag to rename or delete.", parent=self)
            return
        old = self.tags[selection[0]]
        new = self.new_var.get().strip()
        if new == old:
            self.destroy()
            return
        if not new and not messagebox.askyesno(
            "Delete tag", f"Remove '{old}' from every recording?", parent=self
        ):
            return
        self.destroy()
        self.on_rename(old, new)


class HistoryDialog(tk.Toplevel):
    def __init__(self, parent, theme, versions, on_restore):
        super().__init__(parent)
        self.title("Note History")
        self.geometry("560x360")
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.versions = versions
        self.on_restore = on_restore

        ttk.Label(
            self,
            text="Previous versions kept by your sync server. Restoring saves that version as the current note.",
            foreground=theme["muted_fg"],
            wraplength=520,
        ).pack(anchor=tk.W, padx=12, pady=(12, 6))

        self.listbox = tk.Listbox(
            self,
            bg=theme["panel_bg"],
            fg=theme["fg"],
            selectbackground=theme["select_bg"],
            selectforeground=theme["select_fg"],
            exportselection=False,
            relief=tk.FLAT,
        )
        self.listbox.pack(fill=tk.BOTH, expand=True, padx=12)
        for version in versions:
            record = version.get("record") or {}
            preview = (record.get("note") or "").replace("\n", " ")[:80]
            tags = ", ".join(record.get("tags") or [])
            stamp = str(version.get("storedAt") or "")
            label = f"{stamp[11:19]}  {preview or '(empty note)'}"
            if tags:
                label += f"  [{tags}]"
            self.listbox.insert(tk.END, label)

        buttons = ttk.Frame(self)
        buttons.pack(fill=tk.X, padx=12, pady=12)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Restore", command=self._restore).pack(side=tk.RIGHT, padx=(0, 6))
        force_redraw(self)

    def _restore(self):
        selection = self.listbox.curselection()
        if not selection:
            messagebox.showinfo("Select a version", "Pick a version to restore.", parent=self)
            return
        version = self.versions[selection[0]]
        self.destroy()
        self.on_restore(version.get("record") or {})


class TagEntryDialog(tk.Toplevel):
    """One tag, applied to every selected recording."""

    def __init__(self, parent, theme, count, on_apply):
        super().__init__(parent)
        self.title("Add Tag")
        self.geometry("430x190")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=theme["bg"])
        self.grab_set()
        self.on_apply = on_apply

        ttk.Label(
            self,
            text=f"Tag added to {count} selected recording(s). Existing tags are kept.",
            foreground=theme["muted_fg"],
            wraplength=390,
        ).pack(anchor=tk.W, padx=14, pady=(16, 8))

        self.tag_var = tk.StringVar()
        entry = ttk.Entry(self, textvariable=self.tag_var, width=36)
        entry.pack(anchor=tk.W, padx=14)
        entry.focus_set()
        entry.bind("<Return>", lambda _e: self._apply())

        buttons = ttk.Frame(self)
        buttons.pack(fill=tk.X, padx=14, pady=16)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Add Tag", style="Gold.TButton", command=self._apply).pack(
            side=tk.RIGHT, padx=(0, 6)
        )
        force_redraw(self)

    def _apply(self):
        tag = self.tag_var.get().strip()
        if not tag:
            messagebox.showinfo("Tag needed", "Type a tag name first.", parent=self)
            return
        self.destroy()
        self.on_apply(tag)


class PocketViewer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Desktop Viewer for Pocket")
        self.geometry("1320x780")
        self.minsize(1040, 620)
        self.fonts = pick_fonts(self)
        try:
            self.iconbitmap(resource_path("app_icon.ico"))
        except tk.TclError:
            pass  # icon file missing or unsupported on this platform

        self.client = None
        self.recordings = []
        self.detail_cache = {}
        self.cache = DetailCache()
        self._fetching = set()
        self.text_widgets = []
        self._mono_texts = set()
        self.result_queue = queue.Queue()

        self.config_data = settings_store.load_config()
        self.local_data = settings_store.load_data()
        self.show_hidden_var = tk.BooleanVar(value=False)
        self.sync_client = None
        self.sync_busy = False
        self.sync_dirty = False
        self.last_sync_rev = int(self.local_data.get("lastSyncRev") or 0)

        # Notes are written on a debounce instead of only on "Save Note".
        self.note_dirty = False
        self._loading_note = False
        self._note_save_job = None
        # Undo covers local edits (notes, tags, hiding), independent of sync.
        self._undo_stack = []
        # recording id -> the local record a merge replaced ("changed elsewhere").
        self.conflicts = {}
        # Search hits inside the reading panes, and the summarization poller.
        self._hits = []
        self._hit_index = -1
        self._row_cache = {}
        self._status_poll_job = None
        self._status_poll_tries = 0
        self.font_size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(self.config_data.get("font_size") or 10)))
        self.fonts["size"] = self.font_size

        self.theme_name = self.config_data.get("theme", "dark")

        # Newest-first is the useful default for a list of recordings.
        self.sort_column = "date"
        self.sort_reverse = True
        self._restoring_selection = False

        self._build_menu()
        self._build_layout()
        self._bind_shortcuts()
        self.apply_theme()
        self.after(100, self._poll_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._setup_sync()
        if self.config_data.get("pocket_api_key"):
            self._init_client_and_load()
        else:
            self.status_var.set("No API key set - open Settings to get started")
            self.header_var.set("Welcome to Pocket Viewer")
            self.meta_var.set("File > Settings, or press the Settings button, to add your Pocket API key")
        self._kick_sync()

    # ---------- menu / settings ----------

    def _build_menu(self):
        self.menubar = tk.Menu(self)
        file_menu = tk.Menu(self.menubar, tearoff=0)
        file_menu.add_command(label="Settings...", command=self._open_settings)
        file_menu.add_separator()
        file_menu.add_command(label="Export...", command=self._open_export)
        file_menu.add_command(label="Dump All...", command=self._open_dump_all)
        file_menu.add_command(label="Export Library...", command=self._open_library_export)
        file_menu.add_separator()
        copy_menu = tk.Menu(file_menu, tearoff=0)
        copy_menu.add_command(label="Summary as Markdown", command=lambda: self._copy_content("Summary"))
        copy_menu.add_command(
            label="Summary as Plain Text", command=lambda: self._copy_content("Summary", plain=True)
        )
        copy_menu.add_command(label="Transcript", command=lambda: self._copy_content("Transcript"))
        copy_menu.add_command(label="Notes", command=lambda: self._copy_content("Notes"))
        file_menu.add_cascade(label="Copy", menu=copy_menu)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.destroy)
        self.menubar.add_cascade(label="File", menu=file_menu)

        view_menu = tk.Menu(self.menubar, tearoff=0)
        view_menu.add_command(label="Undo", command=self._undo_last)
        view_menu.add_separator()
        view_menu.add_command(label="Zoom In", command=lambda: self._zoom(1))
        view_menu.add_command(label="Zoom Out", command=lambda: self._zoom(-1))
        view_menu.add_command(label="Reset Zoom", command=lambda: self._zoom(0))
        view_menu.add_separator()
        view_menu.add_command(label="Toggle Dark/Light Theme", command=self._toggle_theme)
        view_menu.add_checkbutton(
            label="Show Hidden Recordings", variable=self.show_hidden_var, command=self._apply_filter
        )
        view_menu.add_separator()
        view_menu.add_command(label="Clear Detail Cache", command=self._clear_detail_cache)
        self.menubar.add_cascade(label="View", menu=view_menu)

        help_menu = tk.Menu(self.menubar, tearoff=0)
        help_menu.add_command(label="Open Log Folder", command=self._open_log_folder)
        help_menu.add_separator()
        help_menu.add_command(label="About", command=self._show_about)
        self.menubar.add_cascade(label="Help", menu=help_menu)

        self._menus = [self.menubar, file_menu, copy_menu, view_menu, help_menu]
        self.config(menu=self.menubar)
        self._recolor_menus(THEMES[self.theme_name])

    def _recolor_menus(self, c):
        # Windows draws the menubar itself, but drop-downs follow these colours.
        for menu in self._menus:
            menu.configure(
                bg=c["panel_bg"],
                fg=c["fg"],
                activebackground=c["select_bg"],
                activeforeground=c["gold"],
                bd=0,
                relief=tk.FLAT,
            )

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
        self._setup_sync()
        self._init_client_and_load()
        self._kick_sync()

    def _bind_shortcuts(self):
        self.bind_all("<Control-f>", lambda _e: self._focus_search())
        self.bind_all("<Control-e>", lambda _e: self._open_export())
        self.bind_all("<Control-d>", lambda _e: self._open_dump_all())
        self.bind_all("<Control-s>", lambda _e: self._save_note_and_break())
        self.bind_all("<Control-z>", lambda _e: self._undo_last())
        self.bind_all("<Control-g>", lambda _e: self._step_hit(1))
        self.bind_all("<Control-Shift-G>", lambda _e: self._step_hit(-1))
        self.bind_all("<Control-plus>", lambda _e: self._zoom(1))
        self.bind_all("<Control-equal>", lambda _e: self._zoom(1))
        self.bind_all("<Control-minus>", lambda _e: self._zoom(-1))
        self.bind_all("<Control-Key-0>", lambda _e: self._zoom(0))
        self.bind_all("<F5>", lambda _e: self._init_client_and_load())
        self.bind_all("<Escape>", lambda _e: self._clear_search())

    def _focus_search(self):
        self.search_entry.focus_set()
        self.search_entry.select_range(0, tk.END)

    def _clear_search(self):
        if self.search_var.get():
            self.search_var.set("")
            self.tree.focus_set()

    # ---------- export / dump all ----------

    @staticmethod
    def export_root():
        root = os.path.join(os.path.expanduser("~"), "Documents", "Desktop Viewer for Pocket Exports")
        os.makedirs(root, exist_ok=True)
        return root

    def _title_for(self, recording_id):
        rec = next((r for r in self.recordings if r.get("id") == recording_id), None)
        return (rec.get("title") if rec else "") or ""

    def _default_export_title(self):
        return self._title_for(self._current_recording_id()) or "Untitled"

    def _cached_detail(self, recording_id):
        """Payload from the session cache, else disk, else None."""
        return self.detail_cache.get(recording_id) or self.cache.load(recording_id)

    def _current_detail(self):
        """(recording id, detail payload or None) for the selected recording."""
        recording_id = self._current_recording_id()
        return (recording_id, self._cached_detail(recording_id)) if recording_id else (None, None)

    def _detail_for_export(self, recording_id):
        """Cache first; only hit the API for recordings never seen before."""
        detail = self._cached_detail(recording_id)
        if detail:
            return detail
        if not self.client:
            raise RuntimeError("Pocket API key is not configured")
        detail = self.client.get_recording(recording_id)
        self.detail_cache[recording_id] = detail
        self.cache.save(recording_id, detail, self._title_for(recording_id))
        return detail

    def _get_export_content(self, content_key):
        """Build export text from the cached payload, not from the widgets: a
        widget can be showing 'Loading...' or '(none)' at the moment of export."""
        recording_id, detail = self._current_detail()
        if not recording_id or not detail:
            return ""
        record = settings_store.get_record(self.local_data, recording_id)
        return content.export_text(content_key, detail, record)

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

    def _open_library_export(self):
        if not self.recordings:
            messagebox.showinfo("Nothing to export", "Load your recordings first.")
            return
        root = filedialog.askdirectory(title="Choose where to export the library")
        if not root:
            return
        self.status_var.set("Exporting library...")
        threading.Thread(target=self._library_export_worker, args=(root,), daemon=True).start()

    def _library_export_worker(self, root):
        def progress(done, total, title):
            self.result_queue.put(("library_progress", done, total, title))

        try:
            folder, written, failed, files = library_export.export_library(
                self.recordings,
                self._detail_for_export,
                self.local_data,
                root,
                include_hidden=self.show_hidden_var.get(),
                progress_cb=progress,
            )
            self.result_queue.put(("library_done", folder, written, failed, files))
        except Exception as e:
            applog.get("export").exception("library export failed")
            self.result_queue.put(("error", f"Library export failed: {e}"))

    # ---------- theme ----------

    def _toggle_theme(self):
        self.theme_name = "dark" if self.theme_name == "light" else "light"
        self.config_data["theme"] = self.theme_name
        settings_store.save_config(self.config_data)
        self.apply_theme()

    def apply_theme(self):
        c = THEMES[self.theme_name]
        sans, serif = self.fonts["sans"], self.fonts["serif"]
        size = self.fonts["size"]
        style = ttk.Style(self)
        style.theme_use("clam")

        self.configure(bg=c["bg"])
        self.option_add("*TCombobox*Listbox.background", c["entry_bg"])
        self.option_add("*TCombobox*Listbox.foreground", c["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", c["select_bg"])
        self.option_add("*TCombobox*Listbox.selectForeground", c["select_fg"])
        self._recolor_menus(c)

        style.configure(
            ".",
            background=c["bg"],
            foreground=c["fg"],
            fieldbackground=c["entry_bg"],
            font=(sans, size),
            borderwidth=0,
        )
        style.configure("TFrame", background=c["bg"])
        style.configure("Header.TFrame", background=c["bg"])
        style.configure(
            "Card.TFrame", background=c["panel_bg"], bordercolor=c["border"], borderwidth=1, relief="solid"
        )
        style.configure("TLabel", background=c["bg"], foreground=c["fg"], font=(sans, size))
        style.configure("Brand.TLabel", background=c["bg"], foreground=c["gold"], font=(serif, 19, "bold"))
        style.configure("Tagline.TLabel", background=c["bg"], foreground=c["muted_fg"], font=(sans, 8, "bold"))
        style.configure("Section.TLabel", background=c["panel_bg"], foreground=c["muted_fg"], font=(sans, 8, "bold"))
        style.configure(
            "SectionCount.TLabel", background=c["panel_bg"], foreground=c["gold"], font=(sans, 9, "bold")
        )
        style.configure("Title.TLabel", background=c["panel_bg"], foreground=c["fg"], font=(serif, 15, "bold"))
        style.configure("Meta.TLabel", background=c["panel_bg"], foreground=c["muted_fg"], font=(sans, 9))
        style.configure("Field.TLabel", background=c["panel_bg"], foreground=c["muted_fg"], font=(sans, 9, "bold"))
        style.configure("FieldLabel.TLabel", background=c["bg"], foreground=c["muted_fg"], font=(sans, 8, "bold"))
        style.configure("Status.TLabel", background=c["bg"], foreground=c["fg"], font=(sans, 9))
        style.configure("Sync.TLabel", background=c["bg"], foreground=c["muted_fg"], font=(sans, 9))
        style.configure("Note.TLabel", background=c["panel_bg"], foreground=c["muted_fg"], font=(sans, 9))
        style.configure("Chip.TLabel", background=c["panel_bg"], foreground=c["gold"], font=(sans, 8, "bold"))
        style.configure("Card.TCheckbutton", background=c["panel_bg"], foreground=c["muted_fg"], font=(sans, 9))
        style.map("Card.TCheckbutton", background=[("active", c["panel_bg"])])

        # Buttons: gold for the single primary action, recessed ghosts for the rest.
        style.configure(
            "TButton",
            background=c["panel_alt"],
            foreground=c["fg"],
            font=(sans, size, "bold"),
            borderwidth=1,
            bordercolor=c["border"],
            lightcolor=c["border"],
            darkcolor=c["border"],
            focusthickness=0,
            padding=(12, 7),
            relief="flat",
        )
        style.map(
            "TButton",
            background=[("active", c["panel_bg"]), ("pressed", c["panel_bg"])],
            foreground=[("disabled", c["hidden_fg"])],
        )
        style.configure(
            "Gold.TButton",
            background=c["gold"],
            foreground=c["gold_text"],
            font=(sans, size, "bold"),
            borderwidth=0,
            focusthickness=0,
            padding=(16, 8),
        )
        style.map(
            "Gold.TButton",
            background=[("active", c["gold_hover"]), ("pressed", c["gold_hover"])],
            foreground=[("active", c["gold_text"])],
        )

        style.configure(
            "TEntry",
            fieldbackground=c["entry_bg"],
            foreground=c["fg"],
            insertcolor=c["fg"],
            bordercolor=c["border"],
            lightcolor=c["border"],
            darkcolor=c["border"],
            padding=(8, 5),
            relief="flat",
        )
        style.map("TEntry", bordercolor=[("focus", c["gold"])])
        style.configure("TCheckbutton", background=c["panel_bg"], foreground=c["fg"], font=(sans, size))
        style.map("TCheckbutton", background=[("active", c["panel_bg"])])
        style.configure(
            "TCombobox",
            fieldbackground=c["entry_bg"],
            background=c["panel_alt"],
            foreground=c["fg"],
            bordercolor=c["border"],
            arrowcolor=c["muted_fg"],
            padding=(6, 4),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", c["entry_bg"])],
            foreground=[("readonly", c["fg"])],
            selectbackground=[("readonly", c["entry_bg"])],
            selectforeground=[("readonly", c["fg"])],
            arrowcolor=[("active", c["gold"])],
        )

        # The recording list: taller rows, quiet headings, gold selected text.
        style.configure(
            "Treeview",
            background=c["panel_bg"],
            fieldbackground=c["panel_bg"],
            foreground=c["fg"],
            font=(sans, size),
            rowheight=30,
            borderwidth=0,
            relief="flat",
        )
        style.map(
            "Treeview", background=[("selected", c["select_bg"])], foreground=[("selected", c["gold"])]
        )
        style.configure(
            "Treeview.Heading",
            background=c["panel_bg"],
            foreground=c["muted_fg"],
            font=(sans, 8, "bold"),
            relief="flat",
            borderwidth=0,
            padding=(8, 8),
        )
        style.map("Treeview.Heading", background=[("active", c["panel_bg"])])

        # Tabs read as a gold-outlined strip rather than system chrome.
        style.configure("TNotebook", background=c["panel_bg"], borderwidth=0, tabmargins=(0, 8, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=c["panel_bg"],
            foreground=c["muted_fg"],
            font=(sans, size, "bold"),
            padding=(16, 8),
            borderwidth=1,
            bordercolor=c["panel_bg"],
            lightcolor=c["panel_bg"],
            darkcolor=c["panel_bg"],
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", c["text_bg"])],
            foreground=[("selected", c["gold"])],
            bordercolor=[("selected", c["gold"])],
        )
        style.configure("TPanedwindow", background=c["bg"])
        style.configure("TSeparator", background=c["border"])
        style.configure(
            "Vertical.TScrollbar",
            background=c["panel_alt"],
            troughcolor=c["bg"],
            bordercolor=c["bg"],
            arrowcolor=c["muted_fg"],
            relief="flat",
            width=10,
        )
        style.map("Vertical.TScrollbar", background=[("active", c["border"])])

        self.tree.tag_configure("hidden", foreground=c["hidden_fg"])

        for widget in self.text_widgets:
            mono = widget in self._mono_texts
            widget.configure(
                bg=c["text_bg"],
                fg=c["text_fg"],
                insertbackground=c["text_fg"],
                selectbackground=c["select_bg"],
                selectforeground=c["select_fg"],
                font=(self.fonts["mono"], max(size - 1, 7)) if mono else (self.fonts["sans"], size),
            )
            # Search hits are painted inside the panes, so they follow the theme.
            widget.tag_configure("search_hit", background=c["select_bg"], foreground=c["gold"])
            widget.tag_configure("search_hit_current", background=c["gold"], foreground=c["gold_text"])

        # Markdown colours live in Text tags, so a theme switch has to repaint.
        recording_id, detail = self._current_detail()
        if detail:
            self._render_detail(recording_id, detail)

        force_redraw(self)

    # ---------- UI construction ----------

    def _build_layout(self):
        header = ttk.Frame(self, style="Header.TFrame", padding=(18, 14, 18, 10))
        header.pack(side=tk.TOP, fill=tk.X)

        brand = ttk.Frame(header, style="Header.TFrame")
        brand.pack(side=tk.LEFT)
        ttk.Label(brand, text="Pocket Viewer", style="Brand.TLabel").pack(anchor=tk.W)
        ttk.Label(brand, text="D E S K T O P   C L I E N T", style="Tagline.TLabel").pack(
            anchor=tk.W, pady=(2, 0)
        )

        controls = ttk.Frame(header, style="Header.TFrame")
        controls.pack(side=tk.LEFT, padx=(30, 0), pady=(6, 0))

        ttk.Label(controls, text="SEARCH", style="FieldLabel.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        self.search_entry = ttk.Entry(controls, textvariable=self.search_var, width=26)
        self.search_entry.pack(side=tk.LEFT)
        ttk.Button(controls, text="Refresh", style="Gold.TButton", command=self._init_client_and_load).pack(
            side=tk.LEFT, padx=(12, 0)
        )
        for label, command in (
            ("Settings", self._open_settings),
            ("Theme", self._toggle_theme),
            ("Export", self._open_export),
            ("Dump All", self._open_dump_all),
        ):
            ttk.Button(controls, text=label, command=command).pack(side=tk.LEFT, padx=(6, 0))

        status_box = ttk.Frame(header, style="Header.TFrame")
        status_box.pack(side=tk.RIGHT, pady=(6, 0))
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(status_box, textvariable=self.status_var, style="Status.TLabel").pack(anchor=tk.E)
        self.sync_status_var = tk.StringVar(value="")
        self.sync_label = ttk.Label(status_box, textvariable=self.sync_status_var, style="Sync.TLabel")
        self.sync_label.pack(anchor=tk.E)

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)

        body = ttk.Frame(self, style="Header.TFrame", padding=(18, 12, 18, 16))
        body.pack(fill=tk.BOTH, expand=True)
        paned = ttk.PanedWindow(body, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Left: the library card.
        list_card = ttk.Frame(paned, style="Card.TFrame", padding=(12, 10, 12, 8))
        list_head = ttk.Frame(list_card, style="Card.TFrame")
        list_head.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(list_head, text="L I B R A R Y", style="Section.TLabel").pack(side=tk.LEFT)
        self.count_var = tk.StringVar(value="")
        ttk.Label(list_head, textvariable=self.count_var, style="SectionCount.TLabel").pack(side=tk.RIGHT)

        facets = ttk.Frame(list_card, style="Card.TFrame")
        facets.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(facets, text="TAG", style="Field.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.tag_filter_var = tk.StringVar(value=ALL_TAGS)
        self.tag_filter = ttk.Combobox(
            facets, textvariable=self.tag_filter_var, values=[ALL_TAGS], width=12, state="readonly"
        )
        self.tag_filter.pack(side=tk.LEFT)
        self.tag_filter.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())
        ttk.Label(facets, text="WHEN", style="Field.TLabel").pack(side=tk.LEFT, padx=(10, 4))
        self.period_var = tk.StringVar(value=PERIODS[0])
        self.period_pick = ttk.Combobox(
            facets, textvariable=self.period_var, values=list(PERIODS), width=11, state="readonly"
        )
        self.period_pick.pack(side=tk.LEFT)
        self.period_pick.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        columns = ("date", "title", "duration", "tags")
        self.tree = ttk.Treeview(list_card, columns=columns, show="headings", selectmode="extended")
        for column in columns:
            self.tree.heading(column, command=lambda c=column: self._sort_by(c))
        self.tree.column("date", width=120, anchor=tk.W)
        self.tree.column("title", width=250, anchor=tk.W)
        self.tree.column("duration", width=70, anchor=tk.CENTER)
        self.tree.column("tags", width=100, anchor=tk.W)
        vsb = ttk.Scrollbar(list_card, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<KeyPress-h>", self._toggle_hidden_key)
        self.tree.bind("<KeyPress-t>", self._bulk_tag)
        self.tree.bind("<Control-a>", self._select_all_rows)
        paned.add(list_card, weight=1)
        self._update_sort_headings()

        # Right: the reading card.
        detail_card = ttk.Frame(paned, style="Card.TFrame", padding=(16, 12, 12, 8))
        heading = ttk.Frame(detail_card, style="Card.TFrame")
        heading.pack(fill=tk.X, pady=(0, 10))
        self.header_var = tk.StringVar(value="Select a recording")
        ttk.Label(
            heading, textvariable=self.header_var, style="Title.TLabel", wraplength=680, justify=tk.LEFT
        ).pack(anchor=tk.W)
        meta_row = ttk.Frame(heading, style="Card.TFrame")
        meta_row.pack(fill=tk.X, pady=(4, 0))
        self.meta_var = tk.StringVar(value="")
        ttk.Label(meta_row, textvariable=self.meta_var, style="Meta.TLabel").pack(side=tk.LEFT)
        self.chip_var = tk.StringVar(value="")
        ttk.Label(meta_row, textvariable=self.chip_var, style="Chip.TLabel").pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(detail_card)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.summary_text = self._make_text_tab("Summary", breakdown_button=True)
        self.transcript_text = self._make_text_tab("Transcript")
        self.mindmap_text = self._make_text_tab("Mind Map")
        self._make_notes_tab("Notes")
        self.raw_text = self._make_text_tab("Raw JSON", mono=True)

        paned.add(detail_card, weight=2)
        self._update_count()

    def _update_count(self):
        records = self.local_data.get("records") or {}
        hidden = sum(
            1 for rec in self.recordings if (records.get(rec.get("id")) or {}).get("hidden")
        )
        suffix = f"  \u00b7  {hidden} hidden" if hidden else ""
        self.count_var.set(f"{len(self.recordings)} recordings{suffix}")

    def _make_text_tab(self, name, breakdown_button=False, mono=False):
        frame = ttk.Frame(self.notebook, style="Card.TFrame", padding=(6, 6, 0, 0))
        if breakdown_button:
            bar = ttk.Frame(frame, style="Card.TFrame")
            bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 6))
            ttk.Button(
                bar, text="Break Down Further (AI)", style="Gold.TButton", command=self._on_breakdown_click
            ).pack(side=tk.LEFT, padx=(2, 0))

        text = tk.Text(
            frame,
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=0,
            padx=14,
            pady=12,
            font=(self.fonts["mono"] if mono else self.fonts["sans"], 9 if mono else self.fonts["size"]),
        )
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=vsb.set, state=tk.DISABLED)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.notebook.add(frame, text=name)
        self.text_widgets.append(text)
        if mono:
            self._mono_texts.add(text)
        return text

    def _make_notes_tab(self, name):
        frame = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)

        ttk.Label(frame, text="TAGS (COMMA SEPARATED)", style="Field.TLabel").pack(anchor=tk.W, pady=(4, 0))
        self.tags_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.tags_var).pack(fill=tk.X, pady=(4, 0))

        notes_head = ttk.Frame(frame, style="Card.TFrame")
        notes_head.pack(fill=tk.X, pady=(12, 0))
        ttk.Label(notes_head, text="NOTES", style="Field.TLabel").pack(side=tk.LEFT)
        self.preview_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            notes_head,
            text="Markdown preview",
            variable=self.preview_var,
            command=self._render_note_preview,
            style="Card.TCheckbutton",
        ).pack(side=tk.RIGHT)

        text_frame = ttk.Frame(frame, style="Card.TFrame")
        text_frame.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self.notes_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=0,
            padx=12,
            pady=10,
            font=(self.fonts["sans"], self.fonts["size"]),
        )
        self.notes_text.bind("<KeyRelease>", self._note_changed)
        self.preview_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=0,
            padx=12,
            pady=10,
            font=(self.fonts["sans"], self.fonts["size"]),
            state=tk.DISABLED,
        )
        vsb = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self.notes_text.yview)
        self.notes_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.notes_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.text_widgets.append(self.notes_text)
        self.text_widgets.append(self.preview_text)

        bottom = ttk.Frame(frame, style="Card.TFrame")
        bottom.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(bottom, text="Save Note", style="Gold.TButton", command=self._save_note).pack(side=tk.LEFT)
        ttk.Button(bottom, text="Tags...", command=self._open_tag_manager).pack(side=tk.LEFT, padx=(8, 0))
        self.tag_pick_var = tk.StringVar()
        self.tag_pick = ttk.Combobox(
            bottom, textvariable=self.tag_pick_var, values=[], width=16, state="readonly"
        )
        self.tag_pick.pack(side=tk.LEFT, padx=(8, 0))
        self.tag_pick.bind("<<ComboboxSelected>>", self._insert_picked_tag)
        self._refresh_tag_choices()
        self.note_status_var = tk.StringVar(value="")
        ttk.Label(bottom, textvariable=self.note_status_var, style="Note.TLabel").pack(side=tk.LEFT, padx=10)

        self.notebook.add(frame, text=name)
        return frame

    @staticmethod
    def _set_text(widget, content):
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert(tk.END, content or "(none)")
        widget.configure(state=tk.DISABLED)

    def _set_markdown(self, widget, text, placeholder=False):
        """Render markdown in place. Placeholder lines like "no summary yet"
        stay muted so they don't read as content."""
        markdown_view.render(
            widget,
            text,
            THEMES.get(self.theme_name) or THEMES["dark"],
            self.fonts,
            placeholder=placeholder,
            on_link=webbrowser.open,
        )

    # ---------- hide/archive ----------

    def _on_right_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        if row_id not in self.tree.selection():
            self.tree.selection_set(row_id)
        ids = self._selected_ids()
        count = len(ids)
        menu = tk.Menu(self, tearoff=0)
        if settings_store.is_hidden(self.local_data, row_id):
            menu.add_command(
                label=f"Unhide {count} recordings" if count > 1 else "Unhide",
                command=lambda: self._set_hidden_many(ids, False),
            )
        else:
            menu.add_command(
                label=f"Hide {count} recordings" if count > 1 else "Hide",
                command=lambda: self._set_hidden_many(ids, True),
            )
        menu.add_command(
            label=f"Add Tag to {count}..." if count > 1 else "Add Tag...",
            command=lambda: self._bulk_tag(),
        )
        if row_id in self.conflicts:
            menu.add_command(
                label="Restore My Version (changed elsewhere)",
                command=lambda: self._restore_conflict(row_id),
            )
        menu.add_separator()
        if self.sync_client:
            menu.add_command(
                label="Restore Note from Server History...",
                command=lambda: self._open_history(row_id),
            )
        menu.add_command(label="Find Audio URL (diagnostic)", command=lambda: self._inspect_audio(row_id))
        menu.tk_popup(event.x_root, event.y_root)

    def _set_hidden(self, recording_id, hidden):
        self._set_hidden_many([recording_id], hidden)

    def _set_hidden_many(self, recording_ids, hidden):
        recording_ids = [rec_id for rec_id in recording_ids if rec_id]
        if not recording_ids:
            return
        self._push_undo("hide" if hidden else "unhide", recording_ids)
        for recording_id in recording_ids:
            settings_store.set_hidden(self.local_data, recording_id, hidden)
        settings_store.save_data(self.local_data)
        self._apply_filter()
        self._kick_sync()
        self.status_var.set(f"{'Hid' if hidden else 'Unhid'} {len(recording_ids)} recording(s)")

    # ---------- undo, bulk actions, conflicts ----------

    def _push_undo(self, label, recording_ids):
        """Snapshot the records an edit is about to touch, so it can be undone
        locally (no sync server, no second device required)."""
        records = self.local_data.get("records") or {}
        snapshot = {
            rec_id: copy.deepcopy(records[rec_id]) if rec_id in records else None
            for rec_id in recording_ids
        }
        self._undo_stack.append((label, snapshot))
        del self._undo_stack[:-40]

    def _undo_last(self):
        if self.focus_get() is getattr(self, "notes_text", None):
            return  # leave caret-level undo in the editor alone
        if not self._undo_stack:
            self.status_var.set("Nothing to undo")
            return
        label, snapshot = self._undo_stack.pop()
        records = self.local_data.setdefault("records", {})
        for rec_id, record in snapshot.items():
            if record is None:
                records.pop(rec_id, None)
            else:
                records[rec_id] = record
        settings_store.save_data(self.local_data)
        self._apply_filter()
        self._refresh_tag_choices()
        current = self._current_recording_id()
        if current in snapshot and current == self._note_recording_id:
            self._load_note_fields(current)
        self._kick_sync()
        self.status_var.set(f"Undid {label}")

    def _selected_ids(self):
        return tuple(self.tree.selection())

    def _select_all_rows(self, _event=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _toggle_hidden_key(self, _event=None):
        ids = self._selected_ids()
        if not ids:
            return "break"
        hidden = all(settings_store.is_hidden(self.local_data, rec_id) for rec_id in ids)
        self._set_hidden_many(ids, not hidden)
        return "break"

    def _bulk_tag(self, _event=None):
        ids = self._selected_ids()
        if not ids:
            return "break"
        TagEntryDialog(self, THEMES[self.theme_name], len(ids), self._apply_bulk_tag)
        return "break"

    def _apply_bulk_tag(self, tag):
        ids = self._selected_ids()
        tag = (tag or "").strip()
        if not ids or not tag:
            return
        self._push_undo("bulk tag", ids)
        changed = 0
        for rec_id in ids:
            note = settings_store.get_note(self.local_data, rec_id)
            if tag.lower() in [existing.lower() for existing in note["tags"]]:
                continue
            settings_store.set_note(self.local_data, rec_id, note["note"], note["tags"] + [tag])
            changed += 1
        settings_store.save_data(self.local_data)
        self._apply_filter()
        self._refresh_tag_choices()
        if self._note_recording_id in ids:
            self.tags_var.set(", ".join(settings_store.get_note(self.local_data, self._note_recording_id)["tags"]))
        self._kick_sync()
        self.status_var.set(f"Tagged {changed} recording(s) with '{tag}'")

    def _record_conflicts(self, before_map, after_map, incoming):
        """Remember records whose local edits a merge replaced, so a silent
        last-write-wins overwrite becomes visible and reversible."""
        found = 0
        for rec_id in incoming:
            before = before_map.get(rec_id) or {}
            after = after_map.get(rec_id) or {}
            if not before or before == after:
                continue
            edited = any(before.get(stamp) for stamp in ("hiddenAt", "noteAt", "breakdownAt"))
            if edited and any(before.get(field) != after.get(field) for field in ("hidden", "note", "tags", "breakdown")):
                self.conflicts.setdefault(rec_id, copy.deepcopy(before))
                found += 1
        return found

    def _restore_conflict(self, recording_id):
        record = self.conflicts.pop(recording_id, None)
        if not record:
            return
        self._push_undo("conflict restore", [recording_id])
        settings_store.set_hidden(self.local_data, recording_id, bool(record.get("hidden")))
        settings_store.set_note(
            self.local_data, recording_id, record.get("note") or "", record.get("tags") or []
        )
        settings_store.set_breakdown(self.local_data, recording_id, record.get("breakdown") or "")
        settings_store.save_data(self.local_data)
        if recording_id == self._note_recording_id:
            self._load_note_fields(recording_id)
        self._apply_filter()
        self._refresh_tag_choices()
        self._kick_sync()
        self.status_var.set("Restored your version and queued a sync")

    # ---------- notes ----------

    def _current_recording_id(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _load_note_fields(self, recording_id):
        """Point the editor at one recording without marking it modified."""
        note = settings_store.get_note(self.local_data, recording_id)
        self._loading_note = True
        try:
            self.tags_var.set(", ".join(note.get("tags", [])))
            self.notes_text.configure(state=tk.NORMAL)
            self.notes_text.delete("1.0", tk.END)
            self.notes_text.insert(tk.END, note.get("note", ""))
        finally:
            self._loading_note = False
        self._note_recording_id = recording_id
        self.note_dirty = False
        self.note_status_var.set("")
        if self.preview_var.get():
            self._render_note_preview()

    def _save_note(self, autosave=False):
        """Write the editor's contents. `_note_recording_id` is the record the
        editor is actually showing, which is what must be written even if the
        list selection has just moved on."""
        recording_id = self._note_recording_id or self._current_recording_id()
        if not recording_id:
            return
        tags = [t.strip() for t in self.tags_var.get().split(",") if t.strip()]
        note_body = self.notes_text.get("1.0", tk.END).strip()
        record = settings_store.get_record(self.local_data, recording_id)
        if (record.get("note") or "") == note_body and list(record.get("tags") or []) == tags:
            self.note_dirty = False
            if not autosave:
                self.note_status_var.set("No changes to save.")
            return
        self._push_undo("note edit", [recording_id])
        settings_store.set_note(self.local_data, recording_id, note_body, tags)
        settings_store.save_data(self.local_data)
        self.note_dirty = False
        self.note_status_var.set("Saved " + datetime.now().strftime("%H:%M"))
        if self.preview_var.get():
            self._render_note_preview()
        self._apply_filter()  # tags may now match/unmatch a search or tag filter
        self._refresh_tag_choices()
        self._kick_sync()

    def _save_note_and_break(self):
        self._save_note()
        return "break"

    def _note_changed(self, _event=None):
        if self._loading_note or not self._note_recording_id:
            return
        self.note_dirty = True
        self.note_status_var.set("Unsaved...")
        if self._note_save_job:
            self.after_cancel(self._note_save_job)
        self._note_save_job = self.after(1200, self._autosave_note)
        if self.preview_var.get():
            self._render_note_preview()

    def _autosave_note(self):
        self._note_save_job = None
        if self.note_dirty:
            self._save_note(autosave=True)

    def _flush_note(self):
        """Save a pending edit before the editor is repointed at another
        recording; selecting away used to discard whatever was typed."""
        if self._note_save_job:
            self.after_cancel(self._note_save_job)
            self._note_save_job = None
        if self.note_dirty:
            self._save_note(autosave=True)

    def _render_note_preview(self):
        if self.preview_var.get():
            body = self.notes_text.get("1.0", tk.END).strip()
            self._set_markdown(self.preview_text, body or "(empty note)", placeholder=not body)
            self.notes_text.pack_forget()
            self.preview_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        else:
            self.preview_text.pack_forget()
            self.notes_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # ---------- tags / history / diagnostics ----------

    def _refresh_tag_choices(self):
        tags = settings_store.all_tags(self.local_data)
        choices = sorted(tags, key=str.lower)
        self.tag_pick.configure(values=choices)
        self.tag_filter.configure(values=[ALL_TAGS] + choices)
        if self.tag_filter_var.get() not in [ALL_TAGS] + choices:
            self.tag_filter_var.set(ALL_TAGS)

    def _insert_picked_tag(self, _event=None):
        tag = self.tag_pick_var.get().strip()
        if not tag:
            return
        existing = [t.strip() for t in self.tags_var.get().split(",") if t.strip()]
        if tag not in existing:
            existing.append(tag)
        self.tags_var.set(", ".join(existing))
        self.tag_pick_var.set("")

    def _open_tag_manager(self):
        tags = settings_store.all_tags(self.local_data)
        if not tags:
            messagebox.showinfo("No tags yet", "Add a tag to a recording first.")
            return
        TagManagerDialog(self, THEMES[self.theme_name], tags, self._apply_tag_rename)

    def _apply_tag_rename(self, old, new):
        affected = [
            rec_id
            for rec_id, record in (self.local_data.get("records") or {}).items()
            if old in (record.get("tags") or [])
        ]
        self._push_undo("tag rename", affected)
        changed = settings_store.rename_tag(self.local_data, old, new)
        settings_store.save_data(self.local_data)
        self._apply_filter()
        self._refresh_tag_choices()
        recording_id = self._current_recording_id()
        if recording_id:
            # Only the tags field is refreshed: the note body may hold unsaved edits.
            note = settings_store.get_note(self.local_data, recording_id)
            self.tags_var.set(", ".join(note["tags"]))
        self._kick_sync()
        self.status_var.set(
            f"{'Deleted' if not new else 'Renamed'} '{old}' on {changed} recording(s)"
        )

    def _open_history(self, recording_id):
        if not self.sync_client:
            return
        self.status_var.set("Fetching note history...")
        self._start_sync_request("history_loaded", self.sync_client.history, recording_id)

    def _restore_version(self, recording_id, record):
        self._push_undo("history restore", [recording_id])
        settings_store.set_note(
            self.local_data, recording_id, record.get("note") or "", record.get("tags") or []
        )
        settings_store.save_data(self.local_data)
        if self._current_recording_id() == recording_id:
            self._load_note_fields(recording_id)
        self._apply_filter()
        self._refresh_tag_choices()
        self._kick_sync()
        self.status_var.set("Restored from history and queued a sync")

    def _inspect_audio(self, recording_id):
        """Diagnostic for the audio-playback question: look at what the API
        actually returns instead of guessing whether playback is possible."""
        detail = self._cached_detail(recording_id)
        if not detail:
            messagebox.showinfo("Not loaded", "Open this recording first, then try again.")
            return
        candidates = content.find_audio_candidates(detail)
        applog.get("audio").info("audio candidates for %s: %s", recording_id, candidates)
        if not candidates:
            messagebox.showinfo(
                "No audio URL in the API data",
                "This recording's payload contains no audio or media URL, so in-app playback "
                "isn't possible with the current Pocket API.\n\n"
                "The result was written to the log (Help > Open Log Folder).",
            )
            return
        path, url = candidates[0]
        if messagebox.askyesno("Possible audio URL found", f"{path}\n\n{url}\n\nOpen it in your browser?"):
            webbrowser.open(url)

    def _clear_detail_cache(self):
        if not messagebox.askyesno(
            "Clear cache",
            "Delete cached summaries and transcripts?\n\n"
            "They will be fetched again from Pocket when you open a recording.",
        ):
            return
        removed = self.cache.clear()
        self.detail_cache.clear()
        self.status_var.set(f"Cleared {removed} cached recording(s)")

    def _open_log_folder(self):
        self.status_var.set(f"Log folder: {applog.open_log_folder()}")

    # ---------- sync (optional, self-hosted) ----------

    def _setup_sync(self):
        """(Re)build the sync client from Settings; a blank url or token disables sync."""
        self.sync_client = None
        self.sync_status_var.set("")
        url = (self.config_data.get("sync_url") or "").strip()
        token = (self.config_data.get("sync_token") or "").strip()
        if not (url and token):
            return
        try:
            self.sync_client = SyncClient(url, token)
        except ValueError:
            # SyncClient validates the URL; tell the user what to fix.
            self.status_var.set("Sync needs a full http:// or https:// URL - see File > Settings")

    def _kick_sync(self):
        """Request a sync cycle. A save made while a cycle is already running
        marks the data dirty, so another cycle starts as soon as it finishes --
        otherwise an edit made mid-sync would wait for the next save or restart."""
        self.sync_dirty = True
        self._maybe_start_sync()

    def _maybe_start_sync(self):
        if not self.sync_client or self.sync_busy:
            return
        self.sync_busy = True
        self.sync_dirty = False
        self.sync_status_var.set("Syncing...")
        self._start_sync_request("sync_pulled", self.sync_client.pull, self.last_sync_rev)

    def _start_sync_request(self, done_kind, request, *args):
        """Run one sync client call in the background; _poll_queue handles the reply."""
        threading.Thread(target=self._run_sync, args=(done_kind, request) + args, daemon=True).start()

    def _run_sync(self, done_kind, request, *args):
        try:
            self.result_queue.put((done_kind,) + tuple(request(*args)))
        except SyncError as e:
            self.result_queue.put(("sync_failed", str(e)))
        except Exception as e:  # never leave the sync cycle stuck as busy
            self.result_queue.put(("sync_failed", f"Sync error: {e}"))

    def _merge_pulled(self, records, rev):
        """Adopt records from the server (main thread only)."""
        current = self.local_data.get("records") or {}
        merged = merge_records(current, records or {})
        self.last_sync_rev = max(self.last_sync_rev, int(rev or 0))
        self.local_data["lastSyncRev"] = self.last_sync_rev
        lost = self._record_conflicts(current, merged, records or {})
        if merged != current:
            self.local_data["records"] = merged
            settings_store.save_data(self.local_data)
            self._apply_filter()
            # Don't overwrite a note the user is in the middle of typing.
            selected = self._current_recording_id()
            if selected and not self.note_dirty and self.focus_get() is not self.notes_text:
                self._load_note_fields(selected)
        if lost:
            self.status_var.set(
                f"{lost} recording(s) changed on another device - right-click to restore yours"
            )

    # ---------- data loading ----------

    def _init_client_and_load(self):
        api_key = self.config_data.get("pocket_api_key")
        if not api_key:
            self.status_var.set("No API key")
            return
        self.client = PocketClient(api_key)
        # Details are fetched on demand and cached; a refresh means the user
        # wants fresh data, so drop summaries/transcripts fetched earlier.
        self.detail_cache.clear()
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
        except Exception as e:  # never leave the UI stuck on "Loading..."
            self.result_queue.put(("error", f"Unexpected error while loading: {e}"))

    def _on_select(self, _event):
        if self._restoring_selection:
            return
        sel = self.tree.selection()
        if not sel:
            return
        ids = self._selected_ids()
        focus = self.tree.focus()
        recording_id = focus if focus in ids else ids[0]
        rec = next((r for r in self.recordings if r["id"] == recording_id), None)
        if rec is None:
            return
        # Whatever is in the editor belongs to the previous recording.
        self._flush_note()
        if len(ids) > 1:
            self.header_var.set(f"{len(ids)} recordings selected")
            self.meta_var.set("Right-click for bulk hide or tag, Ctrl+A to select all")
            self.chip_var.set("")
        else:
            self.header_var.set(rec.get("title") or "(untitled)")
            self.meta_var.set(fmt_datetime(rec.get("recording_at")))
            self._load_note_fields(recording_id)

        if recording_id in self.detail_cache:
            self._render_detail(recording_id, self.detail_cache[recording_id])
            return

        cached = self.cache.load(recording_id)
        if cached:
            # Show what we have immediately, then refresh in the background.
            self.detail_cache[recording_id] = cached
            self._render_detail(recording_id, cached)
            self.status_var.set("Showing cached copy - refreshing...")
        else:
            for w in (self.summary_text, self.transcript_text, self.mindmap_text, self.raw_text):
                self._set_text(w, "Loading...")
            self.status_var.set("Fetching recording detail...")

        if recording_id in self._fetching:
            return
        self._fetching.add(recording_id)
        threading.Thread(target=self._load_detail_worker, args=(recording_id,), daemon=True).start()

    def _load_detail_worker(self, recording_id):
        try:
            detail = self.client.get_recording(recording_id)
            self.detail_cache[recording_id] = detail
            self.cache.save(recording_id, detail, self._title_for(recording_id))
            self.result_queue.put(("detail_done", recording_id, detail))
        except PocketAPIError as e:
            self.result_queue.put(("detail_failed", recording_id, str(e)))
        except Exception as e:  # never leave the panes stuck on "Loading..."
            self.result_queue.put(("detail_failed", recording_id, f"Unexpected error: {e}"))
        finally:
            self._fetching.discard(recording_id)

    # ---------- AI breakdown ----------

    def _on_breakdown_click(self):
        recording_id = self._current_recording_id()
        if not recording_id:
            messagebox.showinfo("No selection", "Select a recording first.")
            return
        cfg = dict(self.config_data)
        try:
            spec = llm_client.resolve(cfg)
        except llm_client.LLMError as exc:
            messagebox.showinfo(
                "AI is not set up",
                f"{exc}\n\nFile > Settings > AI Breakdown",
            )
            return
        detail = self.detail_cache.get(recording_id)
        if not detail:
            messagebox.showinfo("Still loading", "Wait for the recording detail to finish loading.")
            return
        source = content.summary_markdown(detail) or content.transcript_text(detail)
        if not source:
            messagebox.showinfo("Nothing to break down", "This recording has no summary or transcript yet.")
            return

        self.status_var.set(f"Asking {spec['label']} ({spec['model']}) for a breakdown...")
        threading.Thread(
            target=self._breakdown_worker, args=(recording_id, cfg, source), daemon=True
        ).start()

    def _breakdown_worker(self, recording_id, cfg, source):
        try:
            result = llm_client.breakdown_summary(cfg, source)
            self.result_queue.put(("breakdown_done", recording_id, result))
        except llm_client.LLMError as exc:
            self.result_queue.put(("error", str(exc)))
        except Exception as exc:
            self.result_queue.put(("error", f"Unexpected error during AI breakdown: {exc}"))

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
                    self.cache.prune([r.get("id") for r in items if r.get("id")])
                    self._apply_filter()
                    self.status_var.set(f"{len(items)} recordings loaded")
                elif kind == "detail_done":
                    _, recording_id, detail = msg
                    sel = self.tree.selection()
                    if sel and sel[0] == recording_id:
                        self._render_detail(recording_id, detail)
                        self.status_var.set("Ready")
                elif kind == "detail_failed":
                    _, recording_id, err = msg
                    # With a cached copy on screen this is a refresh failure, not
                    # a reason to interrupt the user with a dialog.
                    if recording_id in self.detail_cache:
                        self.status_var.set(f"Couldn't refresh - {err}")
                    else:
                        self.status_var.set("Error")
                        messagebox.showerror("Error", err)
                elif kind == "breakdown_done":
                    _, recording_id, result = msg
                    settings_store.set_breakdown(self.local_data, recording_id, result)
                    settings_store.save_data(self.local_data)
                    sel = self.tree.selection()
                    if sel and sel[0] == recording_id:
                        detail = self._cached_detail(recording_id)
                        if detail:
                            self._render_detail(recording_id, detail)
                    self._kick_sync()
                    self.status_var.set("AI breakdown saved with this recording")
                elif kind == "history_loaded":
                    _, recording_id, versions = msg
                    if not versions:
                        self.status_var.set("No earlier versions on the server yet")
                    else:
                        HistoryDialog(
                            self, THEMES[self.theme_name], versions,
                            lambda record: self._restore_version(recording_id, record),
                        )
                elif kind == "library_progress":
                    _, done, total, title = msg
                    self.status_var.set(f"Exporting library... {done}/{total} - {title}")
                elif kind == "library_done":
                    _, folder, written, failed, files = msg
                    self.status_var.set(f"Library exported: {written} recording(s), {files} file(s)")
                    note = f"Saved {written} recording(s) and {files} file(s) to:\n{folder}"
                    if failed:
                        note += f"\n\n{failed} could not be exported (see Help > Open Log Folder)."
                    messagebox.showinfo("Library exported", note)
                    try:
                        os.startfile(folder)
                    except (AttributeError, OSError):
                        pass
                elif kind == "sync_pulled":
                    _, rev, records = msg
                    self._merge_pulled(records, rev)
                    self._start_sync_request(
                        "sync_pushed", self.sync_client.push, dict(self.local_data.get("records") or {})
                    )
                elif kind == "sync_pushed":
                    _, rev, merged = msg
                    self._merge_pulled(merged, rev)
                    self.sync_busy = False
                    self.sync_status_var.set("Synced " + datetime.now().strftime("%H:%M"))
                    settings_store.save_data(self.local_data)
                    if self.sync_dirty:
                        self._maybe_start_sync()
                elif kind == "sync_failed":
                    _, err = msg
                    self.sync_busy = False
                    self.sync_status_var.set("Sync failed")
                    self.status_var.set(err)
                    applog.get("sync").warning("sync failed: %s", err)
                elif kind == "error":
                    _, err = msg
                    self.status_var.set("Error")
                    messagebox.showerror("Error", err)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    # ---------- list rendering / filtering ----------

    SORT_KEYS = {
        "date": lambda rec: rec.get("recording_at") or "",
        "title": lambda rec: (rec.get("title") or "").lower(),
        "duration": lambda rec: rec.get("duration") or 0,
        "tags": lambda rec: ", ".join(rec.get("tags") or []).lower(),
    }
    COLUMN_LABELS = {"date": "Date", "title": "Title", "duration": "Length", "tags": "Tags"}

    def _sort_by(self, column):
        if column == self.sort_column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column
            self.sort_reverse = column == "date"
        self._apply_filter()

    def _update_sort_headings(self):
        for column, label in self.COLUMN_LABELS.items():
            if column == self.sort_column:
                label += " v" if self.sort_reverse else " ^"
            self.tree.heading(column, text=label)

    @staticmethod
    def _within_period(iso_str, cutoff):
        if cutoff is None:
            return True
        if not iso_str:
            return False
        try:
            stamp = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        except ValueError:
            return False
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone().replace(tzinfo=None)
        return stamp >= cutoff

    def _period_cutoff(self):
        period = self.period_var.get()
        if period == "This year":
            return datetime.now().replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        days = PERIOD_DAYS.get(period)
        return datetime.now() - timedelta(days=days) if days else None

    def _sync_rows(self, rows):
        """Update the tree in place. Deleting and reinserting every row on each
        keystroke is what made a large library stutter and jump to the top."""
        existing = set(self.tree.get_children())
        wanted = {rec_id for _key, rec_id, _values, _hidden in rows}
        removed = existing - wanted
        if removed:
            self.tree.delete(*removed)
            for stale in removed:
                self._row_cache.pop(stale, None)
        for _key, rec_id, values, is_hidden in rows:
            tags = ("hidden",) if is_hidden else ()
            fingerprint = (values, tags)
            if rec_id in existing:
                # Touching every row is what costs time at library scale; only
                # rows whose cells actually changed need to be written.
                if self._row_cache.get(rec_id) != fingerprint:
                    self.tree.item(rec_id, values=values, tags=tags)
                    self._row_cache[rec_id] = fingerprint
            else:
                self.tree.insert("", tk.END, iid=rec_id, values=values, tags=tags)
                self._row_cache[rec_id] = fingerprint
        order = [rec_id for _key, rec_id, _values, _hidden in rows]
        if list(self.tree.get_children()) != order:
            for index, rec_id in enumerate(order):
                self.tree.move(rec_id, "", index)

    def _apply_filter(self):
        needle = self.search_var.get().strip().lower()
        show_hidden = self.show_hidden_var.get()
        tag_wanted = self.tag_filter_var.get() or ALL_TAGS
        cutoff = self._period_cutoff()
        cached_hits = self.cache.search(needle) if needle else set()
        selected = self.tree.selection()
        focus = self.tree.focus()

        # Read the records map directly: two helper calls per recording build
        # two throwaway dicts each, which dominated the cost at library scale.
        records = self.local_data.get("records") or {}
        rows = []
        for rec in self.recordings:
            rec_id = rec.get("id")
            if not rec_id:
                continue
            record = records.get(rec_id) or {}
            is_hidden = bool(record.get("hidden"))
            if is_hidden and not show_hidden:
                continue
            local_tags = [str(tag) for tag in record.get("tags") or []]
            note_body = record.get("note") or ""
            pocket_tags = [str(tag) for tag in rec.get("tags") or []]
            if tag_wanted != ALL_TAGS and tag_wanted.lower() not in {
                tag.lower() for tag in local_tags + pocket_tags
            }:
                continue
            if not self._within_period(rec.get("recording_at"), cutoff):
                continue
            if needle:
                haystack = " ".join(
                    (
                        (rec.get("title") or "").lower(),
                        " ".join(pocket_tags).lower(),
                        " ".join(local_tags).lower(),
                        note_body.lower(),
                    )
                )
                # Cached summaries/transcripts extend search well beyond titles
                # and local notes, without fetching every recording up front.
                if needle not in haystack and rec_id not in cached_hits:
                    continue
            rows.append(
                (
                    self.SORT_KEYS[self.sort_column](rec),
                    rec_id,
                    (
                        fmt_datetime(rec.get("recording_at")),
                        rec.get("title") or "(untitled)",
                        fmt_duration(rec.get("duration")),
                        ", ".join(pocket_tags),
                    ),
                    is_hidden,
                )
            )

        rows.sort(key=lambda row: row[0], reverse=self.sort_reverse)
        self._sync_rows(rows)

        # In-place updates keep the selection, so only restore it if a row was
        # filtered out from under it.
        if selected and all(self.tree.exists(iid) for iid in selected):
            if tuple(self.tree.selection()) != tuple(selected):
                self._restoring_selection = True
                try:
                    self.tree.selection_set(selected)
                    if focus and self.tree.exists(focus):
                        self.tree.focus(focus)
                finally:
                    self._restoring_selection = False

        self._update_sort_headings()
        self._update_count()
        if needle:
            self.status_var.set(
                f"{len(rows)} match{'es' if len(rows) != 1 else ''}"
                + (f" - {len(cached_hits)} from cached summaries/transcripts" if cached_hits else "")
            )
        self._highlight_search()


    def _render_detail(self, recording_id, detail):
        breakdown = settings_store.get_breakdown(self.local_data, recording_id)
        self._set_markdown(
            self.summary_text,
            content.summary_display(detail, breakdown),
            placeholder=not (content.summary_markdown(detail) or breakdown),
        )
        mindmap = content.mindmap_text(detail)
        self._set_markdown(self.mindmap_text, mindmap or "(no mind map yet)", placeholder=not mindmap)
        self._set_text(self.transcript_text, content.transcript_text(detail) or "(no transcript)")
        self._set_text(self.raw_text, content.raw_json(detail))

        status = content.summary_status_label(detail)
        if recording_id in self.conflicts:
            status += "  \u00b7  changed elsewhere"
        self.chip_var.set(status)
        if content.is_processing(detail):
            self._schedule_status_poll(recording_id)
        else:
            self._cancel_status_poll()
        self._highlight_search()

    # ---------- search inside the reading panes ----------

    HIGHLIGHT_MAX = 300

    def _reading_panes(self):
        """Widgets that get hit highlighting, in notebook order."""
        return (self.summary_text, self.transcript_text, self.mindmap_text)

    def _highlight_search(self):
        needle = self.search_var.get().strip()
        for widget in self.text_widgets:
            widget.tag_remove("search_hit", "1.0", tk.END)
            widget.tag_remove("search_hit_current", "1.0", tk.END)
        self._hits = []
        self._hit_index = -1
        if len(needle) < 2:
            return
        for widget in self._reading_panes():
            start = "1.0"
            while len(self._hits) < self.HIGHLIGHT_MAX:
                found = widget.search(needle, start, tk.END, nocase=True)
                if not found:
                    break
                end = f"{found}+{len(needle)}c"
                widget.tag_add("search_hit", found, end)
                self._hits.append((widget, found, needle))
                start = end
        if self._hits:
            self._focus_hit(0)

    def _focus_hit(self, index):
        if not self._hits:
            return
        self._hit_index = index % len(self._hits)
        widget, position, needle = self._hits[self._hit_index]
        for other in self.text_widgets:
            other.tag_remove("search_hit_current", "1.0", tk.END)
        widget.tag_add("search_hit_current", position, f"{position}+{len(needle)}c")
        order = (self.summary_text, self.transcript_text, self.mindmap_text, None, self.raw_text)
        for tab, candidate in enumerate(order):
            if candidate is widget:
                self.notebook.select(tab)
                break
        widget.see(position)

    def _step_hit(self, direction):
        if not self._hits:
            self._highlight_search()
        if not self._hits:
            self.status_var.set("No matches in this recording")
            return
        self._focus_hit(self._hit_index + direction)
        self.status_var.set(f"Match {self._hit_index + 1} of {len(self._hits)}")

    # ---------- summarization progress ----------

    def _schedule_status_poll(self, recording_id):
        """Pocket summarizes asynchronously; re-fetch the detail a few times so
        "processing" turns into the real summary without a manual refresh."""
        self._cancel_status_poll()
        if not self.client:
            return
        self._status_poll_tries = 0
        self._status_poll_job = self.after(15000, lambda: self._poll_processing(recording_id))

    def _cancel_status_poll(self):
        if self._status_poll_job:
            try:
                self.after_cancel(self._status_poll_job)
            except tk.TclError:
                pass
            self._status_poll_job = None

    def _poll_processing(self, recording_id):
        self._status_poll_job = None
        self._status_poll_tries += 1
        if self._status_poll_tries > 20 or not self.client:
            return
        if recording_id != self._current_recording_id():
            return
        if recording_id in self._fetching:
            self._status_poll_job = self.after(15000, lambda: self._poll_processing(recording_id))
            return
        self._fetching.add(recording_id)
        self.status_var.set("Checking whether Pocket finished summarizing...")
        threading.Thread(target=self._load_detail_worker, args=(recording_id,), daemon=True).start()

    # ---------- clipboard / zoom / shutdown ----------

    def _copy_content(self, key, plain=False):
        recording_id, detail = self._current_detail()
        if not recording_id or not detail:
            messagebox.showinfo("Nothing to copy", "Select a recording first.")
            return
        record = settings_store.get_record(self.local_data, recording_id)
        text = content.export_text(key, detail, record)
        if not text:
            messagebox.showinfo("Nothing to copy", f"No {key.lower()} for this recording.")
            return
        if plain and key == "Summary":
            text = markdown_view.to_plain(text)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status_var.set(f"Copied {key.lower()} - {len(text):,} characters")

    def _zoom(self, direction):
        size = self.font_size if direction == 0 else self.font_size + direction
        size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, size))
        if size == self.font_size:
            return
        self.font_size = size
        self.fonts["size"] = size
        self.config_data["font_size"] = size
        settings_store.save_config(self.config_data)
        self.apply_theme()
        self.status_var.set(f"Text size {size} pt")

    def _on_close(self):
        self._flush_note()
        self._cancel_status_poll()
        self.destroy()


def _enable_dpi_awareness():
    """Tk renders at 96 DPI unless the process opts in, which looks blurry on a
    scaled Windows display."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


if __name__ == "__main__":
    applog.setup()
    _enable_dpi_awareness()
    # Two copies would rewrite data.json over each other.
    lock = single_instance.InstanceLock(os.path.join(settings_store.config_dir(), "app.lock"))
    if not lock.acquire():
        splash = tk.Tk()
        splash.withdraw()
        messagebox.showinfo(
            "Desktop Viewer for Pocket",
            "Desktop Viewer for Pocket is already running.\n\n"
            "Two copies would overwrite each other's notes, so this one will close.",
        )
        splash.destroy()
        sys.exit(0)
    try:
        app = PocketViewer()
        app.mainloop()
    except Exception:
        applog.get().exception("fatal error")
    finally:
        lock.release()
