"""Per-user config storage for Desktop Viewer for Pocket.

Keys and local-only data (hidden recordings, notes/tags) live outside the
app's install directory so the app can be distributed/shared without
carrying anyone's secrets, and so multiple users on the same machine (or a
reinstalled/updated exe) don't lose their settings.

Windows: %APPDATA%\\DesktopViewerForPocket\\
Other:   ~/.config/DesktopViewerForPocket/
"""
import json
import os
import sys

APP_NAME = "DesktopViewerForPocket"

_CONFIG_DEFAULTS = {
    "pocket_api_key": "",
    "gemini_api_key": "",
    "gemini_model": "gemini-flash-latest",
}

_DATA_DEFAULTS = {
    "hidden": [],   # list of recording ids
    "notes": {},    # recording id -> {"note": str, "tags": [str]}
}


def _config_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def _config_path():
    return os.path.join(_config_dir(), "config.json")


def _data_path():
    return os.path.join(_config_dir(), "data.json")


def _load(path, defaults):
    if not os.path.exists(path):
        return dict(defaults)
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    except (json.JSONDecodeError, OSError):
        return dict(defaults)
    merged = dict(defaults)
    merged.update(loaded)
    return merged


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    os.replace(tmp, path)


def load_config():
    return _load(_config_path(), _CONFIG_DEFAULTS)


def save_config(cfg):
    merged = dict(_CONFIG_DEFAULTS)
    merged.update(cfg)
    _save(_config_path(), merged)


def load_data():
    return _load(_data_path(), _DATA_DEFAULTS)


def save_data(data):
    merged = dict(_DATA_DEFAULTS)
    merged.update(data)
    _save(_data_path(), merged)
