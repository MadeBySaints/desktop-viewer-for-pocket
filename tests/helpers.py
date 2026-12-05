"""Shared test setup: isolated per-user directories, a Tk stub, and a helper
that starts the real sync server on a free local port.

The app's real config directory is never touched: each test points
XDG_CONFIG_HOME/APPDATA at a fresh temp dir before settings are read.
"""
import os
import subprocess
import sys
import tempfile
import time
import types
import urllib.request

SERVER_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sync_server", "sync_server.py"
)


def isolate():
    """Point the app's per-user files at a brand new temporary directory."""
    root = tempfile.mkdtemp(prefix="dvtp-test-")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(root, "config")
    os.environ["APPDATA"] = os.path.join(root, "appdata")
    return root


def install_tk_stub():
    """Import pocket_viewer without a display by stubbing just enough of Tk."""
    if "tkinter" in sys.modules and getattr(sys.modules["tkinter"], "_dvtp_stub", False):
        return

    tk = types.ModuleType("tkinter")

    class _Base:
        def __init__(self, *args, **kwargs):
            pass

    for name in ("Tk", "Toplevel", "Frame", "Menu", "Text", "Widget", "Listbox"):
        setattr(tk, name, type(name, (_Base,), {}))
    tk.END = "end"
    tk.NORMAL = "normal"
    tk.DISABLED = "disabled"
    tk.LEFT = tk.RIGHT = tk.TOP = tk.BOTTOM = tk.BOTH = tk.X = tk.Y = "x"
    tk.W = tk.E = tk.CENTER = "c"
    tk.WORD = "word"
    tk.FLAT = "flat"
    tk.TclError = type("TclError", (Exception,), {})
    tk.StringVar = type("StringVar", (), {"__init__": lambda self, **kwargs: None})
    tk.BooleanVar = tk.StringVar

    messagebox = types.ModuleType("tkinter.messagebox")
    for name in ("showinfo", "showerror", "askyesno"):
        setattr(messagebox, name, lambda *a, **k: True)
    ttk = types.ModuleType("tkinter.ttk")
    for name in (
        "Frame", "Label", "Button", "Entry", "Combobox", "Scrollbar", "Treeview",
        "Notebook", "PanedWindow", "Checkbutton", "Style",
    ):
        setattr(ttk, name, type(name, (_Base,), {}))
    filedialog = types.ModuleType("tkinter.filedialog")
    filedialog.askdirectory = lambda *a, **k: ""
    font = types.ModuleType("tkinter.font")
    font.families = lambda *a, **k: ["Segoe UI", "Georgia", "Consolas"]
    tk.messagebox, tk.ttk, tk.filedialog, tk.font = messagebox, ttk, filedialog, font
    tk._dvtp_stub = True
    for module in (tk, messagebox, ttk, filedialog, font):
        sys.modules[module.__name__] = module


def read_text(path):
    """Read a file without leaving an unclosed-handle warning behind."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def free_port():
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_sync_server(db, token, **extra_env):
    """Start sync_server.py against `db` on a free port; returns (process, port)."""
    port = free_port()
    env = dict(
        os.environ,
        SYNC_TOKEN=token,
        SYNC_DB=db,
        SYNC_PORT=str(port),
        SYNC_HOST="127.0.0.1",
        **extra_env,
    )
    proc = subprocess.Popen(
        [sys.executable, SERVER_PATH], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as response:
                if response.status == 200:
                    return proc, port
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("server exited:\n" + proc.stdout.read())
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("server never became ready")
