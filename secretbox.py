"""Keep API keys and the sync token out of plaintext in config.json.

Windows has DPAPI, which encrypts a value against the current user account: a
copied %APPDATA% folder (or a backup, or a support bundle) no longer carries a
usable credential. There is no stdlib equivalent elsewhere, so on other
platforms values are stored as-is and this module is a pass-through.

The stored form is a prefix plus base64, so a config file written before this
existed (plaintext) still loads, and re-saving upgrades it in place.
"""
import base64
import ctypes
import sys

PREFIX = "dpapi:"
_ENTROPY = b"DesktopViewerForPocket"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _available():
    return sys.platform == "win32"


def _blob(data):
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _entropy_blob():
    return _blob(_ENTROPY)


def protect(value):
    """Encrypt a secret for storage. Returns the value unchanged if DPAPI is
    unavailable or refuses (a settings save must never fail over this)."""
    if not value or not _available() or value.startswith(PREFIX):
        return value
    try:
        data_in, _keep_in = _blob(value.encode("utf-8"))
        entropy, _keep_entropy = _entropy_blob()
        data_out = _DataBlob()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(data_in),
            "Desktop Viewer for Pocket",
            ctypes.byref(entropy),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            return value
        try:
            raw = ctypes.string_at(data_out.pbData, data_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(data_out.pbData)
        return PREFIX + base64.b64encode(raw).decode("ascii")
    except (AttributeError, OSError, ValueError):
        return value


def unprotect(value):
    """Decrypt a stored secret. A value this account cannot read comes back as
    an empty string, which the UI already treats as "not configured"."""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    if not _available():
        return ""
    try:
        data_in, _keep_in = _blob(base64.b64decode(value[len(PREFIX):]))
        entropy, _keep_entropy = _entropy_blob()
        data_out = _DataBlob()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(data_in),
            None,
            ctypes.byref(entropy),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(data_out),
        )
        if not ok:
            return ""
        try:
            return ctypes.string_at(data_out.pbData, data_out.cbData).decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(data_out.pbData)
    except (AttributeError, OSError, ValueError):
        return ""


def is_protected(value):
    return isinstance(value, str) and value.startswith(PREFIX)
