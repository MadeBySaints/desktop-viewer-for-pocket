"""The "Ask your library" window.

Retrieval happens in `library_index`, the prompt and citation rules live in
`ask`, and the provider call is `llm_client.ask_library`. This file is only the
window: a question box, a streaming answer, and the excerpts the answer was
allowed to use, each of which opens its recording.
"""
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

import ask
import llm_client
import markdown_view


class AskDialog(tk.Toplevel):
    def __init__(self, app, config, index, theme, on_open):
        super().__init__(app)
        self.app = app
        self.config_data = config
        self.index = index
        self.theme = theme
        self.on_open = on_open
        self.title("Ask your library")
        self.geometry("900x640")
        self.minsize(680, 460)
        self.transient(app)

        self._queue = queue.Queue()
        self._cancel = None
        self._passages = []
        self._streaming = False
        self._answer = ""

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _event: self._close())
        self.after(80, self._poll)
        self.question_entry.focus_set()

    # ---------- layout ----------
    def _build(self):
        card = ttk.Frame(self, style="Card.TFrame", padding=14)
        card.pack(fill=tk.BOTH, expand=True)

        ttk.Label(card, text="ASK YOUR LIBRARY", style="Field.TLabel").pack(anchor=tk.W)
        row = ttk.Frame(card, style="Card.TFrame")
        row.pack(fill=tk.X, pady=(6, 8))
        self.question_var = tk.StringVar()
        self.question_entry = ttk.Entry(row, textvariable=self.question_var)
        self.question_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.question_entry.bind("<Return>", lambda _event: self._ask())
        self.ask_button = ttk.Button(row, text="Ask", style="Gold.TButton", command=self._ask)
        self.ask_button.pack(side=tk.LEFT, padx=(8, 0))
        self.cancel_button = ttk.Button(row, text="Cancel", command=self._cancel_run, state=tk.DISABLED)
        self.cancel_button.pack(side=tk.LEFT, padx=(6, 0))

        self.status_var = tk.StringVar(
            value="Answers come only from your recordings, with the excerpts they used."
        )
        ttk.Label(card, textvariable=self.status_var, style="Note.TLabel").pack(anchor=tk.W)

        paned = ttk.PanedWindow(card, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, pady=(8, 0))

        answer_frame = ttk.Frame(paned, style="Card.TFrame")
        self.answer_text = tk.Text(
            answer_frame,
            wrap=tk.WORD,
            relief=tk.FLAT,
            borderwidth=0,
            padx=12,
            pady=10,
            font=(self.app.fonts["sans"], self.app.fonts["size"]),
            state=tk.DISABLED,
        )
        answer_vsb = ttk.Scrollbar(answer_frame, orient=tk.VERTICAL, command=self.answer_text.yview)
        self.answer_text.configure(yscrollcommand=answer_vsb.set)
        answer_vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.answer_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        paned.add(answer_frame, weight=3)

        sources_frame = ttk.Frame(paned, style="Card.TFrame", padding=(0, 6, 0, 0))
        ttk.Label(
            sources_frame, text="SOURCES (DOUBLE-CLICK TO OPEN)", style="Field.TLabel"
        ).pack(anchor=tk.W, pady=(2, 2))
        self.sources = ttk.Treeview(
            sources_frame, columns=("#", "recording", "excerpt"), show="headings", height=7
        )
        self.sources.heading("#", text="#")
        self.sources.heading("recording", text="Recording")
        self.sources.heading("excerpt", text="Excerpt")
        self.sources.column("#", width=40, anchor=tk.CENTER, stretch=False)
        self.sources.column("recording", width=240, stretch=False)
        self.sources.column("excerpt", width=520)
        sources_vsb = ttk.Scrollbar(sources_frame, orient=tk.VERTICAL, command=self.sources.yview)
        self.sources.configure(yscrollcommand=sources_vsb.set)
        sources_vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.sources.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.sources.bind("<Double-1>", self._open_selected_source)
        paned.add(sources_frame, weight=2)

        self._apply_text_colors()
        self._set_answer("Ask a question about anything you have recorded.\n")

    def _apply_text_colors(self):
        palette = self.theme or {}
        for widget in (self.answer_text,):
            widget.configure(
                bg=palette.get("panel_bg", "#1b1722"),
                fg=palette.get("text_fg", "#efe7d8"),
                insertbackground=palette.get("gold", "#d8a94a"),
            )

    # ---------- running a question ----------
    def _ask(self):
        if self._streaming:
            return
        question = self.question_var.get().strip()
        if len(question) < 3:
            self.status_var.set("Type a question first.")
            return
        try:
            spec = llm_client.resolve(self.config_data)
        except llm_client.LLMError as exc:
            messagebox.showinfo(
                "AI is not set up", f"{exc}\n\nFile > Settings > AI Breakdown", parent=self
            )
            return
        hits = self.index.search(question, limit=12)
        passages = ask.select_passages(hits)
        if not passages:
            self._passages = []
            self.sources.delete(*self.sources.get_children())
            self._set_answer(
                "Nothing in your library matched that yet.\n\n"
                "Open a recording once so it gets indexed, or try different words."
            )
            self.status_var.set("No matching excerpts.")
            return

        self._passages = ask.citations(passages)
        self._fill_sources()
        self._answer = ""
        self._set_answer("Searching your recordings...\n")
        self.status_var.set(f"Asking {spec['label']} ({spec['model']})...")
        self._streaming = True
        self._cancel = threading.Event()
        self.ask_button.configure(state=tk.DISABLED)
        self.cancel_button.configure(state=tk.NORMAL)
        threading.Thread(
            target=self._worker, args=(question, passages), daemon=True
        ).start()

    def _worker(self, question, passages):
        try:
            text, _chosen = llm_client.ask_library(
                self.config_data,
                question,
                passages,
                on_delta=lambda piece: self._queue.put(("delta", piece)),
                cancel=self._cancel,
            )
            self._queue.put(("done", text))
        except llm_client.Cancelled:
            self._queue.put(("cancelled",))
        except llm_client.LLMError as exc:
            self._queue.put(("failed", str(exc)))
        except Exception as exc:  # never leave the window stuck on "Searching..."
            self._queue.put(("failed", f"Unexpected error: {exc}"))

    def _cancel_run(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status_var.set("Cancelling...")

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                message = self._queue.get_nowait()
                kind = message[0]
                if kind == "delta":
                    self._append(message[1])
                elif kind == "done":
                    self._finish(message[1])
                elif kind == "cancelled":
                    self._finish(None, "Cancelled.")
                elif kind == "failed":
                    self._finish(None, message[1], error=True)
        except queue.Empty:
            pass
        self.after(80, self._poll)

    # ---------- answer rendering ----------
    def _start_streaming_answer(self):
        self.answer_text.configure(state=tk.NORMAL)
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.configure(state=tk.DISABLED)

    def _set_answer(self, text):
        self.answer_text.configure(state=tk.NORMAL)
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert(tk.END, text)
        self.answer_text.configure(state=tk.DISABLED)

    def _append(self, piece):
        if not self._streaming:
            return
        if not self._answer:
            self._start_streaming_answer()
        self._answer += piece
        self.answer_text.configure(state=tk.NORMAL)
        self.answer_text.insert(tk.END, piece)
        self.answer_text.see(tk.END)
        self.answer_text.configure(state=tk.DISABLED)

    def _finish(self, text, message=None, error=False):
        self._streaming = False
        self._cancel = None
        self.ask_button.configure(state=tk.NORMAL)
        self.cancel_button.configure(state=tk.DISABLED)
        if text is None:
            self.status_var.set(message or "No answer.")
            if error:
                self._set_answer(message or "The request failed.")
                messagebox.showerror("Ask your library", message or "The request failed.", parent=self)
            elif self._answer:
                self._render_answer(self._answer)
            return
        self._answer = text
        self._render_answer(text)
        cited = ask.cited_numbers(text)
        self.status_var.set(
            f"Answer from {len(cited)} cited excerpt{'s' if len(cited) != 1 else ''}"
            f" of {len(self._passages)} retrieved."
            if cited
            else "Answer ready - check the sources below."
        )

    def _render_answer(self, text):
        markdown_view.render(
            self.answer_text,
            text,
            self.theme or {},
            self.app.fonts,
            placeholder=False,
            on_link=webbrowser.open,
        )

    # ---------- sources ----------
    def _fill_sources(self):
        self.sources.delete(*self.sources.get_children())
        for row in self._passages:
            self.sources.insert(
                "",
                tk.END,
                iid=str(row["number"]),
                values=(
                    row["number"],
                    (row["heading"] or row["recording_id"])[:60],
                    (row["snippet"] or "").replace("\n", " ")[:120],
                ),
            )

    def _open_selected_source(self, _event=None):
        selection = self.sources.selection()
        if not selection:
            return
        try:
            row = self._passages[int(selection[0]) - 1]
        except (ValueError, IndexError):
            return
        self.on_open(row["recording_id"], self._needle_for(row))

    def _needle_for(self, passage):
        text = (passage.get("text") or "").lower()
        for word in (self.question_var.get() or "").lower().split():
            word = "".join(character for character in word if character.isalnum())
            if len(word) >= 4 and word in text:
                return word
        return ""

    def _close(self):
        if self._cancel is not None:
            self._cancel.set()
        try:
            self.destroy()
        except tk.TclError:
            pass
