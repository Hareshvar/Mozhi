"""The Sarvam API key, stored encrypted with Windows DPAPI (current user).

`secrets.bin` under %APPDATA%\\Mozhi\\ holds the key encrypted so only this
Windows user on this machine can read it. A developer can override it with the
SARVAM_API_KEY environment variable (or the repo's .env, loaded by mozhi.env).
Every key that is loaded is registered with the log redactor.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from mozhi import config
from mozhi.logging_setup import register_secret

ENV_VAR = "SARVAM_API_KEY"
_ENTROPY = b"Mozhi/sarvam-key/v1"  # extra input so other apps' DPAPI blobs don't match


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _take(blob: _Blob) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        _kernel32.LocalFree(blob.pbData)


def protect(data: bytes) -> bytes:
    out = _Blob()
    entropy = _blob(_ENTROPY)
    if not _crypt32.CryptProtectData(
        ctypes.byref(_blob(data)),
        "Mozhi",
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    ):
        raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
    return _take(out)


def unprotect(data: bytes) -> bytes:
    out = _Blob()
    entropy = _blob(_ENTROPY)
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(_blob(data)),
        None,
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    ):
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
    return _take(out)


def save_api_key(key: str) -> None:
    key = key.strip()
    if not key:
        raise ValueError("empty API key")
    register_secret(key)
    path = config.secrets_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(protect(key.encode("utf-8")))
    os.replace(tmp, path)


def load_api_key() -> str | None:
    """The key from SARVAM_API_KEY if set, else from secrets.bin, else None."""
    key = os.environ.get(ENV_VAR, "").strip()
    if not key:
        path = config.secrets_path()
        if path.exists():
            key = unprotect(path.read_bytes()).decode("utf-8").strip()
    if key:
        register_secret(key)
    return key or None


def delete_api_key() -> None:
    config.secrets_path().unlink(missing_ok=True)
