"""Turn-taking rules between the two directions (Architecture.md §5.2).

- **Echo gate:** while Mozhi plays the outgoing translation into the call, and
  for a short tail after, the incoming capture is replaced with silence. If the
  other person is on speakerphone, Mozhi's own voice comes back through the call;
  without the gate Mozhi would translate its own translation.
- **Echo text check:** a backup for echo that arrives after the tail (slow
  networks). An incoming sentence whose translation closely matches something
  the host said a moment ago is the host's own words coming back, and is dropped.
- The English queue and the 30 s cap live in the pipeline (`max_backlog_s`).

Phase 4: the gate is **echo-aware** (Implementation.md Phase 4, item 9a). The
always-on gate threw away the other person's words whenever they talked over
Mozhi's voice (80 s in a 2.5-minute call). Now:
- `OutgoingTap` records the loudness envelope of what Mozhi plays into the call,
  with the time each piece actually plays, and `GatedSource` records the
  envelope of the incoming capture (before any gating).
- After each stretch of outgoing voice, `EchoAwareGate.poll` correlates the two
  at 0.2-1.5 s delays. If the incoming capture follows Mozhi's voice, there is
  echo: the gate switches on (silence during outgoing playback + 1 s). After a
  few clean stretches it switches off again.
- Incoming turns that overlap outgoing playback get a stricter text check.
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
# Turns heard while Mozhi's voice was going into the call are likelier to be echo.
ECHO_TEXT_SIMILARITY_OVERLAP = 0.6

# Envelope correlation (echo detection).
FRAME_S = 0.02
ECHO_MIN_DELAY_S = 0.2
ECHO_MAX_DELAY_S = 1.5
ENVELOPE_FLOOR_DB = -60.0  # quieter than this counts as silence
INCOMING_MIN_DB = -50.0  # incoming quieter than this during playback: nothing came back
MIN_STRETCH_S = 1.0  # outgoing stretches shorter than this are not judged
MAX_STRETCH_S = 12.0  # only the last part of a long stretch is judged
STRETCH_GAP_S = 0.3  # outgoing pieces closer than this form one stretch
ECHO_CORRELATION = 0.55  # tune with a live speakerphone call
ECHO_CLEAN_STRETCHES = 3  # clean stretches in a row before the gate switches off
GATE_AUTO, GATE_ALWAYS, GATE_NEVER = "auto", "always", "never"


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


def frame_of(t: float) -> int:
    return int(round(t / FRAME_S))


class Envelope:
    """Loudness (dB) per 20 ms frame, keyed by frame number (time / 20 ms)."""

    def __init__(self, keep_s: float = 60.0):
        self.keep_frames = int(keep_s / FRAME_S)
        self._db: dict[int, float] = {}
        self._newest = 0

    def add(self, t_start: float, audio: np.ndarray, samplerate: int) -> None:
        x = np.asarray(audio, dtype=np.float32)
        if x.ndim == 2:
            x = x.mean(axis=1)
        n = max(1, int(round(samplerate * FRAME_S)))
        k0 = frame_of(t_start)
        for i in range(len(x) // n):
            piece = x[i * n : (i + 1) * n]
            rms = float(np.sqrt(np.mean(piece * piece)))
            value = max(ENVELOPE_FLOOR_DB, 20 * np.log10(rms) if rms > 0 else ENVELOPE_FLOOR_DB)
            k = k0 + i
            self._db[k] = max(value, self._db.get(k, ENVELOPE_FLOOR_DB))
            self._newest = max(self._newest, k)
        if len(self._db) > self.keep_frames * 1.5:
            cutoff = self._newest - self.keep_frames
            self._db = {k: v for k, v in self._db.items() if k >= cutoff}

    def window(self, k0: int, k1: int) -> np.ndarray:
        return np.array([self._db.get(k, ENVELOPE_FLOOR_DB) for k in range(k0, k1)])

    def forget_after(self, t: float) -> None:
        k = frame_of(t)
        self._db = {key: v for key, v in self._db.items() if key <= k}


class OutgoingTap:
    """Wraps the CABLE Input sink: records when each piece of Mozhi's voice plays.

    Everything else (queued_seconds, clear, last_sound_time...) passes through,
    so the pipeline and the plain EchoGate see the real sink.
    """

    def __init__(self, sink, clock: Callable[[], float] = time.perf_counter):
        self._sink = sink
        self.clock = clock
        self.envelope = Envelope()
        self.stretches: list[list[float]] = []  # [start, end] play times, merged

    def __getattr__(self, name):
        return getattr(self._sink, name)

    def enqueue(self, audio: np.ndarray) -> None:
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size:
            start = self.clock() + self._sink.queued_seconds()
            end = start + len(audio) / self._sink.samplerate
            self.envelope.add(start, audio, self._sink.samplerate)
            if self.stretches and start - self.stretches[-1][1] <= STRETCH_GAP_S:
                self.stretches[-1][1] = max(self.stretches[-1][1], end)
            else:
                self.stretches.append([start, end])
            del self.stretches[:-50]
        self._sink.enqueue(audio)

    def clear(self) -> None:
        now = self.clock()
        self._sink.clear()
        self.envelope.forget_after(now)
        self.stretches = [[a, min(b, now)] for a, b in self.stretches if a < now]

    def overlaps(self, t0: float, t1: float, tail_s: float = ECHO_MAX_DELAY_S) -> bool:
        """Did Mozhi's voice (or its echo, up to tail_s later) overlap [t0, t1]?"""
        return any(a < t1 and t0 < b + tail_s for a, b in self.stretches)


def echo_score(
    outgoing: np.ndarray,
    incoming_at: Callable[[int], np.ndarray],
    min_delay_s: float = ECHO_MIN_DELAY_S,
    max_delay_s: float = ECHO_MAX_DELAY_S,
) -> tuple[float, float]:
    """Best correlation of the outgoing envelope with the incoming one, and its delay.

    incoming_at(d) returns the incoming envelope shifted by d frames, the same
    length as `outgoing`. (0.0, 0.0) if there is nothing to judge.
    """
    if len(outgoing) * FRAME_S < MIN_STRETCH_S or outgoing.std() < 3.0:
        return 0.0, 0.0
    best, best_delay = 0.0, 0.0
    for d in range(int(round(min_delay_s / FRAME_S)), int(round(max_delay_s / FRAME_S)) + 1):
        inc = incoming_at(d)
        if inc.max() < INCOMING_MIN_DB or inc.std() < 1.0:
            continue
        c = float(np.corrcoef(outgoing, inc)[0, 1])
        if c > best:
            best, best_delay = c, d * FRAME_S
    return best, best_delay


class EchoAwareGate:
    """The echo gate, switched on only while echo is actually coming back.

    mode "auto" (default) decides from the envelopes; "always" is the Phase 3
    behaviour; "never" turns the gate off.
    """

    def __init__(
        self,
        base: EchoGate,
        tap: OutgoingTap,
        incoming: Envelope,
        mode: str = GATE_AUTO,
        threshold: float = ECHO_CORRELATION,
        clean_to_clear: int = ECHO_CLEAN_STRETCHES,
        on_change: Callable[[bool, float], None] | None = None,
    ):
        self.base = base
        self.tap = tap
        self.incoming = incoming
        self.mode = mode
        self.threshold = threshold
        self.clean_to_clear = clean_to_clear
        self.on_change = on_change or (lambda active, score: None)
        self.active = mode == GATE_ALWAYS
        self.enabled = True  # the session turns the gate off in pass-through
        self.clean_run = 0
        self.echo_stretches = 0
        self.judged: list[dict] = []
        self._judged_upto = 0.0

    def closed(self) -> bool:
        return self.enabled and self.active and self.base.closed()

    def poll(self, now: float | None = None) -> list[dict]:
        """Judge every outgoing stretch whose echo window has fully arrived."""
        now = self.tap.clock() if now is None else now
        results = []
        for start, end in list(self.tap.stretches):
            if end <= self._judged_upto or end + ECHO_MAX_DELAY_S + 0.1 > now:
                continue
            self._judged_upto = end
            start = max(start, end - MAX_STRETCH_S)
            k0, k1 = frame_of(start), frame_of(end)
            if (k1 - k0) * FRAME_S < MIN_STRETCH_S:
                continue
            out = self.tap.envelope.window(k0, k1)
            score, delay = echo_score(out, lambda d, a=k0, b=k1: self.incoming.window(a + d, b + d))
            result = {"start": start, "end": end, "score": round(score, 3), "delay_s": delay}
            self.judged.append(result)
            results.append(result)
            self._update(score)
        return results

    def _update(self, score: float) -> None:
        if self.mode != GATE_AUTO:
            return
        if score >= self.threshold:
            self.echo_stretches += 1
            self.clean_run = 0
            if not self.active:
                self.active = True
                self.on_change(True, score)
        elif self.active:
            self.clean_run += 1
            if self.clean_run >= self.clean_to_clear:
                self.active = False
                self.clean_run = 0
                self.on_change(False, score)


class GatedSource:
    """Wraps the incoming capture: silence while the gate is closed, plus optional gain.

    Silence (not dropping) keeps the audio clock steady, so VAD simply hears a
    pause and ends any turn in progress. If `envelope` is given, the capture's
    loudness is recorded there first (before gating) for echo detection.
    """

    def __init__(
        self,
        source,
        gate: EchoGate | EchoAwareGate | None = None,
        gain_db: float = 0.0,
        envelope: Envelope | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ):
        self.source = source
        self.samplerate = source.samplerate
        self.gate = gate
        self.gain_db = gain_db
        self.envelope = envelope
        self.clock = clock
        self.gated = False
        self.gated_seconds = 0.0
        self._env_buf = np.zeros(0, dtype=np.float32)
        self._env_t = 0.0  # time of the first sample in _env_buf

    def _record(self, block: np.ndarray) -> None:
        """Feed the envelope whole 20 ms frames (capture blocks are often 10 ms)."""
        mono = block.mean(axis=1) if block.ndim == 2 else block
        now = self.clock()
        expected = now - len(mono) / self.samplerate  # the block ends now
        if (
            not self._env_buf.size
            or abs(self._env_t + len(self._env_buf) / self.samplerate - expected) > 0.1
        ):
            self._env_buf = np.zeros(0, dtype=np.float32)
            self._env_t = expected
        self._env_buf = np.concatenate([self._env_buf, mono.astype(np.float32)])
        n = int(round(self.samplerate * FRAME_S))
        whole = len(self._env_buf) // n * n
        if whole:
            self.envelope.add(self._env_t, self._env_buf[:whole], self.samplerate)
            self._env_t += whole / self.samplerate
            self._env_buf = self._env_buf[whole:]

    def read(self) -> np.ndarray:
        block = self.source.read()
        if not block.size:
            return block
        if self.envelope is not None:
            self._record(block)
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

    def is_echo(self, incoming_text: str, overlapped: bool = False) -> bool:
        threshold = (
            min(self.threshold, ECHO_TEXT_SIMILARITY_OVERLAP) if overlapped else self.threshold
        )
        return self.match(incoming_text) >= threshold
