"""Minimal .env loader for development (no extra dependency).

Reads KEY=VALUE lines from the repo's .env into os.environ, without
overriding variables that are already set. Comments (#) and blank lines are
skipped; surrounding quotes and whitespace are stripped. Any SARVAM_API_KEY
found is registered with the log redactor straight away.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from mozhi.logging_setup import register_secret

REPO_ROOT = Path(__file__).resolve().parents[1]
_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        key, value = m.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value.strip()
    return values


def load_env(path: Path | None = None) -> dict[str, str]:
    """Load .env into os.environ (existing variables win). Returns what the file held."""
    if path is None and getattr(sys, "frozen", False):
        return {}  # the installed app uses only the key saved (encrypted) in Settings
    path = path or REPO_ROOT / ".env"
    if not path.exists():
        return {}
    values = parse_env(path.read_text(encoding="utf-8"))
    for key, value in values.items():
        if value and key not in os.environ:
            os.environ[key] = value
    register_secret(os.environ.get("SARVAM_API_KEY"))
    return values
