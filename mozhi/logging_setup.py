"""Logging for Mozhi: a rotating mozhi.log that never contains the API key.

Redaction happens in two places:
- known secret values registered at runtime with `register_secret()`
  (the Sarvam key, once loaded), replaced wherever they appear;
- patterns that look like a key next to its name (the Sarvam auth header,
  `api_key=...`, `Authorization: Bearer ...`), as a safety net for values
  that were never registered.

Both the message and any traceback text are redacted, on every handler.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

REDACTED = "[REDACTED]"
MIN_SECRET_LEN = 8  # shorter values would redact ordinary words

_secrets: set[str] = set()
_lock = threading.Lock()

_PATTERNS = [
    # api-subscription-key: xxx / "api-subscription-key": "xxx"
    re.compile(r"""(?i)(api[-_]?subscription[-_]?key["']?\s*[:=]\s*["']?)[^\s"',}]+"""),
    # api_key=xxx, apikey: xxx, SARVAM_API_KEY=xxx
    re.compile(r"""(?i)((?:sarvam_)?api[-_]?key["']?\s*[:=]\s*["']?)[^\s"',}]+"""),
    # Authorization: Bearer xxx
    re.compile(r"""(?i)(authorization["']?\s*[:=]\s*["']?(?:bearer\s+)?)[^\s"',}]+"""),
]


def register_secret(value: str | None) -> None:
    """Make sure `value` is never written to any log from now on."""
    if value and len(value) >= MIN_SECRET_LEN:
        with _lock:
            _secrets.add(value)


def redact(text: str) -> str:
    with _lock:
        secrets = sorted(_secrets, key=len, reverse=True)
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: m.group(1) + REDACTED, text)
    return text


class SecretFilter(logging.Filter):
    """Rewrites each record so its message and traceback carry no secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # bad format args: log the raw template instead
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"
_configured = False


def setup_logging(log_dir: Path, level: int = logging.INFO, console: bool = True) -> Path:
    """Configure the root logger. Safe to call more than once."""
    global _configured
    log_file = log_dir / "mozhi.log"
    root = logging.getLogger()
    if _configured:
        return log_file

    root.setLevel(level)
    formatter = logging.Formatter(_FORMAT)
    secret_filter = SecretFilter()

    file_handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handlers: list[logging.Handler] = [file_handler]
    if console and sys.stderr is not None:  # a windowed (installed) app has no console
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(secret_filter)
        root.addHandler(handler)

    _configured = True
    return log_file
