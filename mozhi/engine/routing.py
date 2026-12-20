"""Which Sarvam steps each translation direction uses (Architecture.md §4.1).

Rule: if the target is English, use speech-to-text in translate mode (speech
straight to English text). Otherwise transcribe in the source language, then
Translate to the target. Hindi <-> Tamil goes direct, never through English.
"""

from __future__ import annotations

from dataclasses import dataclass

LANGUAGES = ("en", "ta", "hi")
LANGUAGE_NAMES = {"en": "English", "ta": "Tamil", "hi": "Hindi"}
SARVAM_CODES = {"en": "en-IN", "ta": "ta-IN", "hi": "hi-IN"}


@dataclass(frozen=True)
class Direction:
    source: str  # language spoken into this direction
    target: str  # language played out of it

    @property
    def stt_mode(self) -> str:
        """Saaras mode: 'translate' gives English text directly."""
        return "translate" if self.target == "en" else "transcribe"

    @property
    def needs_translate(self) -> bool:
        return self.target != "en"

    @property
    def steps(self) -> tuple[str, ...]:
        if self.stt_mode == "translate":
            return (f"STT-translate ({self.source}->en)", "TTS en")
        return (
            f"STT ({self.source})",
            f"Translate {self.source}->{self.target}",
            f"TTS {self.target}",
        )

    def describe(self) -> str:
        return " -> ".join(self.steps)


def plan(you_speak: str, they_speak: str) -> tuple[Direction, Direction]:
    """(outgoing: host -> other person, incoming: other person -> host)."""
    for lang in (you_speak, they_speak):
        if lang not in LANGUAGES:
            raise ValueError(f"unsupported language {lang!r}; choose from {LANGUAGES}")
    if you_speak == they_speak:
        raise ValueError("'You speak' and 'They speak' must be different")
    return Direction(you_speak, they_speak), Direction(they_speak, you_speak)
