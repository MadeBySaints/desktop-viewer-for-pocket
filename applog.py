"""Rotating log file plus crash hooks.

A released app with no telemetry needs to leave evidence behind: a failed sync,
a thread that died, an API payload that changed shape. Everything lands in
%APPDATA%\\DesktopViewerForPocket\\logs\\app.log, and Help > Open Log Folder
gives users one place to find it when they report a problem.
"""
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import traceback

import settings_store

_LOGGER_NAME = "dvtp"
_MAX_BYTES = 1_000_000
_BACKUPS = 3


def log_path():
    return os.path.join(settings_store.config_dir(), "logs", "app.log")


def get(name=""):
    return logging.getLogger(f"{_LOGGER_NAME}.{name}" if name else _LOGGER_NAME)


def setup(level=logging.INFO):
    """Attach the file handler (once) and install crash hooks."""
    logger = get()
    logger.setLevel(level)
    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in logger.handlers):
        try:
            os.makedirs(os.path.dirname(log_path()), exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                log_path(), maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8"
            )
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s")
            )
            logger.addHandler(handler)
        except OSError:
            # Logging is a diagnostic aid; it must never stop the app starting.
            pass
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    logger.info("--- app start (python %s) ---", sys.version.split()[0])
    return logger


def _excepthook(exc_type, exc, tb):
    get().critical("Unhandled exception:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))


def _thread_excepthook(args):
    if args.exc_type is SystemExit:
        return
    get().critical(
        "Unhandled exception in thread %s:\n%s",
        getattr(args.thread, "name", "?"),
        "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
    )


def open_log_folder():
    """Return the log directory and try to open it in the file manager."""
    log_dir = os.path.dirname(log_path())
    os.makedirs(log_dir, exist_ok=True)
    try:
        os.startfile(log_dir)  # Windows
    except AttributeError:  # not Windows: try the freedesktop opener instead
        try:
            subprocess.Popen(["xdg-open", log_dir])
        except OSError:
            pass
    except OSError:
        pass
    return log_dir
