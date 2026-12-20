"""Turn-taking rules between the two directions (Architecture.md §5.2).

- **Echo gate:** while Mozhi plays the outgoing translation into the call, and
  for a short tail after, the incoming capture is replaced with silence. If the
  other person is on speakerphone, Mozhi's own voice comes back through the call;
  without the gate Mozhi would translate its own translation.
- **Echo text check:** a backup for echo that arrives after the tail (slow
  networks). An incoming sentence whose translation closely matches something
  the host said a moment ago is the host's own words coming back, and is dropped.
- The English queue and the 30 s cap live in the pipeline (`max_backlog_s`).
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import Protocol

import numpy as np

from mozhi.audio.levels import apply_gain_db

ECHO_TAIL_S = 1.0
ECHO_TEXT_WINDOW_S = 10.0
# Measured with real Sarvam round trips (Phase 3): Mozhi's own words coming back scored
# 0.57-1.00, unrelated sentences at most 0.27, but a real reply that repeats the host
# ("Can you send the truck at 10 AM tomorrow morning?") scored 0.67. Dropping a real
# reply loses information; letting an echo through only replays the host's own words
# in their headphones. So the check is conservative and catches near-verbatim echoes.
ECHO_TEXT_SIMILARITY = 0.8


class OutgoingSink(Protocol):
    last_sound_time: float

    def queued_seconds(self) -> float: ...


class EchoGate:
    """Closed while the outgoing sink has audio queued or played sound within tail_s."""

    def __init__(
        self,
        outgoing: OutgoingSink,
        tail_s: float = ECHO_TAIL_S,
        clock: Callable[[], float] = time.perf_counter,
    ):
        self.outgoing = outgoing
        self.tail_s = tail_s
        self.clock = clock

    def closed(self) -> bool:
        if self.outgoing.queued_seconds() > 0:
            return True
        last = self.outgoing.last_sound_time
        return bool(last) and self.clock() - last < self.tail_s


class GatedSource:
    """Wraps the incoming capture: silence while the gate is closed, plus optional gain.

    Silence (not dropping) keeps the audio clock steady, so VAD simply hears a
    pause and ends any turn in progress.
    """

    def __init__(self, source, gate: EchoGate | None = None, gain_db: float = 0.0):
        self.source = source
        self.samplerate = source.samplerate
        self.gate = gate
        self.gain_db = gain_db
        self.gated = False
        self.gated_seconds = 0.0

    def read(self) -> np.ndarray:
        block = self.source.read()
        if not block.size:
            return block
        self.gated = bool(self.gate and self.gate.closed())
        if self.gated:
            self.gated_seconds += len(block) / self.samplerate
            return np.zeros_like(block)
        if self.gain_db:
            block = apply_gain_db(block, self.gain_db)  # clips to -1..1
        return block


_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def normalise_words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def similarity(a: str, b: str) -> float:
    """Word-level similarity, 0..1 (order-aware)."""
    wa, wb = normalise_words(a), normalise_words(b)
    if not wa or not wb:
        return 0.0
    return SequenceMatcher(None, wa, wb, autojunk=False).ratio()


class EchoTextFilter:
    """Remembers what the host said; flags incoming text that repeats it."""

    def __init__(
        self,
        window_s: float = ECHO_TEXT_WINDOW_S,
        threshold: float = ECHO_TEXT_SIMILARITY,
        min_words: int = 3,
        clock: Callable[[], float] = time.perf_counter,
    ):
        self.window_s = window_s
        self.threshold = threshold
        self.min_words = min_words
        self.clock = clock
        self._recent: deque[tuple[float, str]] = deque(maxlen=20)

    def remember(self, host_text: str) -> None:
        if host_text.strip():
            self._recent.append((self.clock(), host_text))

    def match(self, incoming_text: str) -> float:
        """Best similarity with anything the host said within the window (0 if none)."""
        if len(normalise_words(incoming_text)) < self.min_words:
            return 0.0  # "yes", "okay": too short to judge, and often real replies
        now = self.clock()
        scores = [
            similarity(incoming_text, t) for when, t in self._recent if now - when <= self.window_s
        ]
        return max(scores, default=0.0)

    def is_echo(self, incoming_text: str) -> bool:
        return self.match(incoming_text) >= self.threshold
