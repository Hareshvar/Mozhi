"""A call's folder: transcript.md written turn by turn, and metrics.json.

    %APPDATA%\\Mozhi\\calls\\2026-12-24_1030\\
        transcript.md   both languages, speakers, times (Architecture.md §11)
        metrics.json    per-turn timings and cost; no audio

The transcript is appended and flushed after every turn, so a crash loses at
most the turn in progress.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from mozhi import config
from mozhi.engine.routing import LANGUAGE_NAMES

DROPPED_NOTES = {
    "echo": "not played: Mozhi's own voice coming back through the call",
    "missed": "not played: too far behind",
    "paused": "not sent: paused",
    "offline": "not translated: Sarvam was unreachable (pass-through)",
}


def new_call_dir(started: datetime, root: Path | None = None) -> Path:
    root = root or config.calls_dir()
    base = started.strftime("%Y-%m-%d_%H%M")
    path, n = root / base, 2
    while path.exists():
        path = root / f"{base}-{n}"
        n += 1
    path.mkdir(parents=True)
    return path


class CallRecord:
    def __init__(
        self,
        you_speak: str,
        they_speak: str,
        started: datetime | None = None,
        root: Path | None = None,
    ):
        self.you_speak, self.they_speak = you_speak, they_speak
        self.started = started or datetime.now()
        self.dir = new_call_dir(self.started, root)
        self.transcript_path = self.dir / "transcript.md"
        self.metrics_path = self.dir / "metrics.json"
        self.turns_written = 0
        self._append(
            f"# Call {self.started:%Y-%m-%d %H:%M}\n\n"
            f"You speak {LANGUAGE_NAMES[you_speak]} · They speak {LANGUAGE_NAMES[they_speak]}\n"
        )

    def _append(self, text: str) -> None:
        with self.transcript_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())

    def add_turn(
        self,
        speaker: str,
        source_lang: str,
        target_lang: str,
        wall_time: float,
        source_text: str,
        target_text: str,
        dropped: str = "",
        error: str = "",
    ) -> None:
        """One turn: who spoke, when, what they said and what the other side heard."""
        if not source_text and not target_text and not error:
            return  # noise with no words
        when = time.strftime("%H:%M:%S", time.localtime(wall_time)) if wall_time else "--:--:--"
        langs = f"{LANGUAGE_NAMES[source_lang]} → {LANGUAGE_NAMES[target_lang]}"
        lines = [
            f"\n**{when} · {speaker}** ({langs})\n",
            f"> {source_text or '…'}\n",
        ]
        if target_text:
            lines.append(f">\n> {target_text}\n")
        if dropped:
            lines.append(f"\n_{DROPPED_NOTES.get(dropped, dropped)}_\n")
        if error:
            lines.append(f"\n_translation failed: {error[:200]}_\n")
        self._append("".join(lines))
        self.turns_written += 1

    def end(self, ended: datetime | None = None) -> None:
        ended = ended or datetime.now()
        minutes = (ended - self.started).total_seconds() / 60
        turns = "turn" if self.turns_written == 1 else "turns"
        self._append(
            f"\n---\n\nEnded {ended:%H:%M}, {minutes:.1f} min, {self.turns_written} {turns}.\n"
        )

    def write_metrics(self, data: dict) -> None:
        tmp = self.metrics_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.metrics_path)
