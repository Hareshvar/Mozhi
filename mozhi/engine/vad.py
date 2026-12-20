"""Voice activity detection: Silero VAD v5 (ONNX) and the turn segmenter.

`SileroVad` gives a speech probability for each 32 ms frame (512 samples at
16 kHz). `Segmenter` turns those probabilities into turns: it starts a turn
after a few voiced frames (keeping 300 ms of audio from before the start, so
the first syllable is not cut), ends it after 0.7 s of quiet, and splits long
speech at the next short pause so translation can begin while the person
keeps talking (Architecture.md §4, Implementation.md Phase 2).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512  # samples per frame at 16 kHz (32 ms), fixed by Silero v5
CONTEXT = 64  # samples of the previous frame Silero v5 expects in front of each frame
FRAME_SECONDS = FRAME / SAMPLE_RATE
MODEL_PATH = Path(__file__).with_name("models") / "silero_vad.onnx"


class SileroVad:
    """Speech probability per 512-sample frame; keeps the model's state between frames."""

    def __init__(self, model_path: Path = MODEL_PATH):
        import onnxruntime as ort  # loaded here so unit tests of the segmenter don't need it

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        frame = np.asarray(frame, dtype=np.float32).reshape(-1)
        if frame.size != FRAME:
            raise ValueError(f"Silero needs {FRAME} samples, got {frame.size}")
        x = np.concatenate([self._context, frame])[np.newaxis, :]
        out, self._state = self._session.run(
            None, {"input": x, "state": self._state, "sr": self._sr}
        )
        self._context = frame[-CONTEXT:].copy()
        return float(out.reshape(-1)[0])


class EventKind(StrEnum):
    START = "start"  # a turn began; audio = pre-roll including the frames that confirmed it
    AUDIO = "audio"  # one more frame of the current turn
    END = "end"  # the turn ended; reason says why


@dataclass
class SegmentEvent:
    kind: EventKind
    audio: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    reason: str = ""  # END only: "pause", "split" or "max"
    trailing_silence_s: float = 0.0  # END only: quiet already heard when the turn ended


@dataclass
class SegmenterConfig:
    start_threshold: float = 0.5
    end_threshold: float = (
        0.35  # lower than start, so a soft word mid-sentence doesn't count as quiet
    )
    start_frames: int = 3  # voiced frames in a row needed to start (~100 ms)
    end_silence_s: float = 0.7  # quiet that ends a turn
    preroll_s: float = 0.3
    split_after_s: float = 8.0  # after this long, end at the next short pause
    split_pause_s: float = 0.3
    max_turn_s: float = 15.0  # hard limit for speech with no pause at all

    def frames(self, seconds: float) -> int:
        return max(1, math.ceil(seconds / FRAME_SECONDS - 1e-9))


class Segmenter:
    """State machine from per-frame speech probabilities to turn events."""

    def __init__(self, config: SegmenterConfig | None = None):
        self.cfg = config or SegmenterConfig()
        self._preroll: deque[np.ndarray] = deque(maxlen=self.cfg.frames(self.cfg.preroll_s))
        self._end_frames = self.cfg.frames(self.cfg.end_silence_s)
        self._split_frames = self.cfg.frames(self.cfg.split_pause_s)
        self._split_after = self.cfg.frames(self.cfg.split_after_s)
        self._max_frames = self.cfg.frames(self.cfg.max_turn_s)
        self.reset()

    def reset(self) -> None:
        self.in_turn = False
        self._voiced_run = 0
        self._silent_run = 0
        self._turn_frames = 0
        self._preroll.clear()

    def feed(self, frame: np.ndarray, prob: float) -> list[SegmentEvent]:
        cfg = self.cfg
        if not self.in_turn:
            self._preroll.append(frame)
            self._voiced_run = self._voiced_run + 1 if prob >= cfg.start_threshold else 0
            if self._voiced_run < cfg.start_frames:
                return []
            self.in_turn = True
            self._silent_run = 0
            self._turn_frames = len(self._preroll)
            audio = np.concatenate(list(self._preroll)).astype(np.float32)
            self._preroll.clear()
            return [SegmentEvent(EventKind.START, audio)]

        self._turn_frames += 1
        self._silent_run = self._silent_run + 1 if prob < cfg.end_threshold else 0
        events = [SegmentEvent(EventKind.AUDIO, frame)]
        reason = ""
        if self._silent_run >= self._end_frames:
            reason = "pause"
        elif self._turn_frames >= self._split_after and self._silent_run >= self._split_frames:
            reason = "split"
        elif self._turn_frames >= self._max_frames:
            reason = "max"
        if reason:
            events.append(
                SegmentEvent(
                    EventKind.END,
                    reason=reason,
                    trailing_silence_s=self._silent_run * FRAME_SECONDS,
                )
            )
            self.reset()
        return events


class FrameChunker:
    """Collects audio blocks of any length and returns whole 512-sample frames."""

    def __init__(self, frame: int = FRAME):
        self.frame = frame
        self._buf = np.zeros(0, dtype=np.float32)

    def push(self, block: np.ndarray) -> list[np.ndarray]:
        self._buf = np.concatenate([self._buf, np.asarray(block, dtype=np.float32).reshape(-1)])
        n = len(self._buf) // self.frame
        frames = [self._buf[i * self.frame : (i + 1) * self.frame] for i in range(n)]
        self._buf = self._buf[n * self.frame :]
        return frames


class VoiceDetector:
    """16 kHz audio in, turn events out: chunker + Silero + segmenter."""

    def __init__(self, config: SegmenterConfig | None = None, vad: SileroVad | None = None):
        self.vad = vad or SileroVad()
        self.segmenter = Segmenter(config)
        self.chunker = FrameChunker()
        self.last_prob = 0.0

    def reset(self) -> None:
        """Forget everything heard so far (after Pause or pass-through)."""
        if hasattr(self.vad, "reset"):
            self.vad.reset()
        self.segmenter.reset()
        self.chunker = FrameChunker()
        self.last_prob = 0.0

    def process(self, audio16k: np.ndarray) -> list[SegmentEvent]:
        events: list[SegmentEvent] = []
        for frame in self.chunker.push(audio16k):
            self.last_prob = self.vad(frame)
            events.extend(self.segmenter.feed(frame, self.last_prob))
        return events
