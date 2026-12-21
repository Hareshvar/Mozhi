"""A call's folder, and the history of past calls.

    %APPDATA%\\Mozhi\\calls\\2026-12-24_1030\\
        transcript.md   both languages, speakers, times, number checks (Architecture.md §11)
        call.json       the same turns as data, plus flags, read-backs and cost (history)
        summary.json    the after-call summary (Phase 5)
        metrics.json    per-turn timings and cost; no audio

transcript.md is appended and flushed after every turn, so a crash loses at
most the turn in progress. When the call ends it is written again from
call.json, so flags and read-backs that came after a turn are in it too.

Calls from before Phase 5 have no call.json; history builds what it can from
metrics.json.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from mozhi import config
from mozhi.engine.routing import LANGUAGE_NAMES

log = logging.getLogger(__name__)

DROPPED_NOTES = {
    "echo": "not played: Mozhi's own voice coming back through the call",
    "missed": "not played: too far behind",
    "paused": "not sent: paused",
    "offline": "not translated: Sarvam was unreachable (pass-through)",
}
CALL_ID = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}(-\d+)?$")
SPEAKERS = {"you": "You", "them": "Them", "mozhi": "Mozhi"}


def new_call_dir(started: datetime, root: Path | None = None) -> Path:
    root = root or config.calls_dir()
    base = started.strftime("%Y-%m-%d_%H%M")
    path, n = root / base, 2
    while path.exists():
        path = root / f"{base}-{n}"
        n += 1
    path.mkdir(parents=True)
    return path


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _clock(wall_time: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(wall_time)) if wall_time else "--:--:--"


def _turn_md(t: dict) -> str:
    speaker = SPEAKERS.get(t.get("speaker", ""), t.get("speaker", ""))
    src, tgt = t.get("source_lang", ""), t.get("target_lang", "")
    langs = f"{LANGUAGE_NAMES.get(src, src)} → {LANGUAGE_NAMES.get(tgt, tgt)}"
    if t.get("announcement"):
        lang = LANGUAGE_NAMES.get(tgt, tgt)
        return f"\n**{t.get('time', '')} · Mozhi** (to them, {lang})\n> {t.get('target', '')}\n"
    lines = [f"\n**{t.get('time', '')} · {speaker}** ({langs})\n", f"> {t.get('source') or '…'}\n"]
    if t.get("target"):
        lines.append(f">\n> {t['target']}\n")
    notes = []
    if t.get("dropped"):
        notes.append(DROPPED_NOTES.get(t["dropped"], t["dropped"]))
    if t.get("error"):
        notes.append(f"translation failed: {t['error'][:200]}")
    numbers = t.get("numbers") or {}
    for m in numbers.get("mismatch", []):
        notes.append(
            f"⚠ number check: said {m.get('source') or '—'}, translated {m.get('target') or '—'}"
        )
    rb = t.get("readback") or {}
    if rb.get("values"):
        states = {"confirmed": "✓ confirmed", "not_confirmed": "not confirmed"}
        state = states.get(rb.get("state", ""), rb.get("state", ""))
        notes.append(f"numbers read back ({', '.join(rb['values'])}): {state}")
    if t.get("glossary_note"):
        notes.append(t["glossary_note"])
    if t.get("flagged"):
        notes.append("⚑ flagged by you as a bad translation")
    lines += [f"\n_{n}_\n" for n in notes]
    return "".join(lines)


def render_transcript(call: dict, summary_md: str = "") -> str:
    """The whole transcript as Markdown (and the summary first, when exporting)."""
    started = call.get("started", "")
    try:
        head = datetime.fromisoformat(started).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        head = started
    you, they = call.get("you_speak", ""), call.get("they_speak", "")
    out = [
        f"# Call {head}\n\nYou speak {LANGUAGE_NAMES.get(you, you)} · "
        f"They speak {LANGUAGE_NAMES.get(they, they)}\n"
    ]
    if call.get("glossary"):
        out.append(f"\nGlossary: {', '.join(call['glossary'])}\n")
    if summary_md:
        out.append(f"\n{summary_md.strip()}\n\n---\n\n## Transcript\n")
    turns = call.get("turns", [])
    out += [_turn_md(t) for t in turns if t.get("source") or t.get("target") or t.get("error")]
    if call.get("ended"):
        n = sum(1 for t in turns if not t.get("announcement"))
        word = "turn" if n == 1 else "turns"
        try:
            ended = datetime.fromisoformat(call["ended"]).strftime("%H:%M")
        except ValueError:
            ended = call["ended"]
        out.append(f"\n---\n\nEnded {ended}, {call.get('minutes', 0):.1f} min, {n} {word}.\n")
    return "".join(out)


class CallRecord:
    def __init__(
        self,
        you_speak: str,
        they_speak: str,
        started: datetime | None = None,
        root: Path | None = None,
        glossary: list[str] | None = None,
    ):
        self.you_speak, self.they_speak = you_speak, they_speak
        self.started = started or datetime.now()
        self.dir = new_call_dir(self.started, root)
        self.transcript_path = self.dir / "transcript.md"
        self.metrics_path = self.dir / "metrics.json"
        self.call_path = self.dir / "call.json"
        self.turns_written = 0
        self.turns: list[dict] = []
        self.data: dict = {
            "id": self.dir.name,
            "version": 1,
            "started": self.started.isoformat(timespec="seconds"),
            "ended": None,
            "minutes": 0.0,
            "you_speak": you_speak,
            "they_speak": they_speak,
            "glossary": list(glossary or []),
            "turns": self.turns,
            "cost_inr": 0.0,
            "copied": 0,
        }
        self._append(
            f"# Call {self.started:%Y-%m-%d %H:%M}\n\n"
            f"You speak {LANGUAGE_NAMES[you_speak]} · They speak {LANGUAGE_NAMES[they_speak]}\n"
        )
        self.save()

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
        *,
        key: str = "",
        numbers: dict | None = None,
        readback: dict | None = None,
        flagged: bool = False,
        announcement: str = "",
        glossary_note: str = "",
    ) -> None:
        """One turn: who spoke, when, what they said and what the other side heard."""
        if not source_text and not target_text and not error:
            return  # noise with no words
        side = {"You": "you", "Them": "them", "Mozhi": "mozhi"}.get(speaker, speaker)
        turn = {
            "key": key or f"{side}-{len(self.turns) + 1}",
            "speaker": side,
            "time": _clock(wall_time),
            "wall": round(wall_time, 3),
            "source_lang": source_lang,
            "target_lang": target_lang,
            "source": source_text,
            "target": target_text,
            "dropped": dropped,
            "error": error[:300] if error else "",
            "numbers": numbers or {},
            "readback": readback or {},
            "flagged": flagged,
            "announcement": announcement,
            "glossary_note": glossary_note,
        }
        self.turns.append(turn)
        self._append(_turn_md(turn))
        if not announcement:
            self.turns_written += 1
        self.save()

    def find(self, key: str) -> dict | None:
        return next((t for t in self.turns if t["key"] == key), None)

    def update_turn(self, key: str, **fields) -> bool:
        turn = self.find(key)
        if turn is None:
            return False
        turn.update(fields)
        self.save()
        return True

    def set(self, **fields) -> None:
        self.data.update(fields)
        self.save()

    def save(self) -> None:
        try:
            _write_json(self.call_path, self.data)
        except OSError as exc:
            log.warning("could not write call.json: %s", exc)

    def end(self, ended: datetime | None = None, cost_inr: float | None = None) -> None:
        ended = ended or datetime.now()
        self.data["ended"] = ended.isoformat(timespec="seconds")
        self.data["minutes"] = round((ended - self.started).total_seconds() / 60, 2)
        if cost_inr is not None:
            self.data["cost_inr"] = round(cost_inr, 2)
        self.save()
        # Write the transcript again, now with the flags and read-backs that came later.
        tmp = self.transcript_path.with_suffix(".tmp")
        tmp.write_text(render_transcript(self.data), encoding="utf-8", newline="\n")
        os.replace(tmp, self.transcript_path)

    def write_metrics(self, data: dict) -> None:
        _write_json(self.metrics_path, data)


# ---- history ----


def call_dir(call_id: str, root: Path | None = None) -> Path | None:
    """The folder of a call by its id, or None (never a path outside the calls folder)."""
    if not isinstance(call_id, str) or not CALL_ID.match(call_id):
        return None
    path = (root or config.calls_dir()) / call_id
    return path if path.is_dir() else None


def _from_metrics(path: Path) -> dict:
    """A call.json-like dict for a call recorded before Phase 5."""
    try:
        m = json.loads((path / "metrics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        m = {}
    langs = m.get("languages") or {}
    you, they = langs.get("you_speak", "en"), langs.get("they_speak", "ta")
    turns = []
    for side, speaker in (("outgoing", "you"), ("incoming", "them")):
        src, tgt = (you, they) if speaker == "you" else (they, you)
        for t in (m.get(side) or {}).get("turns", []):
            if not (t.get("source_text") or t.get("target_text")):
                continue
            turns.append(
                {
                    "key": f"{speaker}-{t.get('turn')}",
                    "speaker": speaker,
                    "time": _clock(t.get("wall_start", 0)),
                    "wall": t.get("wall_start", 0),
                    "source_lang": src,
                    "target_lang": tgt,
                    "source": t.get("source_text", ""),
                    "target": t.get("target_text", ""),
                    "dropped": t.get("dropped", ""),
                    "error": t.get("error", ""),
                }
            )
    turns.sort(key=lambda t: t["wall"] or 0)
    started = m.get("started")
    if not started:
        try:
            started = datetime.strptime(path.name[:15], "%Y-%m-%d_%H%M").isoformat(
                timespec="seconds"
            )
        except ValueError:
            started = ""
    walls = [t["wall"] for t in turns if t["wall"]]
    minutes = round((max(walls) - min(walls)) / 60, 2) if len(walls) > 1 else 0.0
    return {
        "id": path.name,
        "version": 0,
        "started": started,
        "ended": None,
        "minutes": minutes,
        "you_speak": you,
        "they_speak": they,
        "glossary": [],
        "turns": turns,
        "cost_inr": (m.get("usage") or {}).get("cost_inr", 0.0),
        "copied": 0,
    }


def _read_call(path: Path) -> dict:
    try:
        return json.loads((path / "call.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _from_metrics(path)


def load_call(call_id: str, root: Path | None = None) -> dict | None:
    path = call_dir(call_id, root)
    if path is None:
        return None
    call = _read_call(path)
    call["id"] = path.name
    try:
        call["summary"] = json.loads((path / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        call["summary"] = None
    return call


def save_summary(call_id: str, summary: dict, root: Path | None = None) -> bool:
    path = call_dir(call_id, root)
    if path is None:
        return False
    _write_json(path / "summary.json", summary)
    return True


def update_call(call_id: str, root: Path | None = None, **fields) -> dict | None:
    """Change call.json of a finished call (e.g. count a copy)."""
    path = call_dir(call_id, root)
    if path is None or not (path / "call.json").exists():
        return None
    call = json.loads((path / "call.json").read_text(encoding="utf-8"))
    call.update(fields)
    _write_json(path / "call.json", call)
    return call


def list_calls(root: Path | None = None) -> list[dict]:
    """Past calls, newest first: id, date, length, languages, turns, flags, cost."""
    root = root or config.calls_dir()
    out = []
    for path in sorted(root.iterdir(), reverse=True) if root.exists() else []:
        if not path.is_dir() or not CALL_ID.match(path.name):
            continue
        call = _read_call(path)
        turns = [t for t in call.get("turns", []) if not t.get("announcement")]
        out.append(
            {
                "id": path.name,
                "started": call.get("started", ""),
                "minutes": call.get("minutes", 0.0),
                "you_speak": call.get("you_speak", ""),
                "they_speak": call.get("they_speak", ""),
                "turns": len(turns),
                "flagged": sum(1 for t in turns if t.get("flagged")),
                "cost_inr": call.get("cost_inr", 0.0),
                "has_summary": (path / "summary.json").exists(),
            }
        )
    return out


def delete_call(call_id: str, root: Path | None = None) -> bool:
    """Remove a call's folder (PRI-03)."""
    path = call_dir(call_id, root)
    if path is None:
        return False
    shutil.rmtree(path)
    return True


def month_cost(year: int, month: int, root: Path | None = None) -> float:
    """What the calls of one month cost (₹), for the monthly cap."""
    prefix = f"{year:04d}-{month:02d}-"
    calls = list_calls(root)
    return round(sum(c["cost_inr"] or 0 for c in calls if c["id"].startswith(prefix)), 2)
