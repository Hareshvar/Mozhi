"""Paths and settings for Mozhi.

All user data lives under %APPDATA%\\Mozhi\\ (Architecture.md §11). Set the
MOZHI_HOME environment variable to use another folder (tests, development).

settings.json never holds secrets: the Sarvam key lives in secrets.bin (DPAPI).
"""

from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

APP_NAME = "Mozhi"
LANGUAGES = ("en", "ta", "hi")

DEFAULT_SETTINGS: dict[str, Any] = {
    "version": 1,
    "first_run_done": False,
    "languages": {"you_speak": "en", "they_speak": "ta"},
    "devices": {
        # Stored by name and endpoint ID; empty until setup picks them.
        "mic": None,
        "headphones": None,
        "laptop_speakers": None,
    },
    "voices": {"en": None, "ta": None, "hi": None},
    "translating_tone": True,
    "switch_default_devices": True,  # during calls: default output = speakers, mic = CABLE Output
    "consent_line": True,  # True: Mozhi says the intro line; False: "I'll tell them myself"
    "readback": True,  # number read-back cards and questions (F11)
    "readback_every_number": False,  # the PRD guardrail: read back every number, times too
    "summary": True,  # write the after-call summary with Sarvam's LLM (F12)
    "dark_mode": False,
    "cost_cap": {"per_call_inr": None, "per_month_inr": None},
    "last_glossary": [],  # the per-call words from Before the call
}


def app_dir() -> Path:
    """Root folder for Mozhi's data (created on first use)."""
    override = os.environ.get("MOZHI_HOME")
    if override:
        root = Path(override)
    else:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        root = Path(appdata) / APP_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def settings_path() -> Path:
    return app_dir() / "settings.json"


def secrets_path() -> Path:
    return app_dir() / "secrets.bin"


def glossary_path() -> Path:
    return app_dir() / "glossary.json"


def calls_dir() -> Path:
    path = app_dir() / "calls"
    path.mkdir(exist_ok=True)
    return path


def logs_dir() -> Path:
    path = app_dir() / "logs"
    path.mkdir(exist_ok=True)
    return path


def _merge(defaults: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    """Defaults overlaid with stored values; nested dicts merged key by key."""
    result = copy.deepcopy(defaults)
    for key, value in stored.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load_settings() -> dict[str, Any]:
    """Load settings.json, filling in any missing keys with defaults.

    A missing or unreadable file gives the defaults (a corrupt file is kept
    aside as settings.json.bad so it can be inspected).
    """
    path = settings_path()
    if not path.exists():
        return copy.deepcopy(DEFAULT_SETTINGS)
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            raise ValueError("settings.json is not an object")
    except (OSError, ValueError) as exc:
        log.warning("Could not read settings (%s); using defaults", exc)
        try:
            path.replace(path.with_suffix(".json.bad"))
        except OSError:
            pass
        return copy.deepcopy(DEFAULT_SETTINGS)
    return _merge(DEFAULT_SETTINGS, stored)


def save_settings(settings: dict[str, Any]) -> None:
    """Write settings.json atomically (temp file, then replace)."""
    path = settings_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
