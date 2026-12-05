"""Secondary windows for the viewer: export, dump-all, tags, history.

Split out of `pocket_viewer.py`, which had grown to one file holding the main
window, six dialogs and every helper. These windows are self-contained: they
receive a theme and their callbacks, and reach into nothing else in the module,
which is what makes the move safe.
"""
import tkinter as tk
from tkinter import messagebox, ttk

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
