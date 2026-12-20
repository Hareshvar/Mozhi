"""Fixed-size ring buffer for audio frames, shared between an audio callback
thread (writer) and the engine (reader).

The audio callback only copies into the buffer, under a short lock, so a slow
reader never blocks capture. When the buffer is full, the oldest frames are
overwritten and counted in `overruns`.
"""

from __future__ import annotations

import threading

import numpy as np


class RingBuffer:
    def __init__(self, capacity_frames: int, channels: int = 1, dtype=np.float32):
        if capacity_frames <= 0:
            raise ValueError("capacity_frames must be positive")
        self.capacity = capacity_frames
        self.channels = channels
        self._buf = np.zeros((capacity_frames, channels), dtype=dtype)
        self._read = 0  # absolute frame counters; index = counter % capacity
        self._write = 0
        self._lock = threading.Lock()
        self.overruns = 0  # frames lost because the reader fell behind

    def _as_2d(self, block: np.ndarray) -> np.ndarray:
        block = np.asarray(block, dtype=self._buf.dtype)
        if block.ndim == 1:
            block = block[:, None]
        if block.shape[1] != self.channels:
            raise ValueError(f"expected {self.channels} channels, got {block.shape[1]}")
        return block

    def write(self, block: np.ndarray) -> None:
        block = self._as_2d(block)
        n = len(block)
        if n == 0:
            return
        if n > self.capacity:  # keep only the newest frames
            block = block[-self.capacity :]
            with self._lock:
                self.overruns += n - self.capacity
            n = self.capacity
        with self._lock:
            start = self._write % self.capacity
            first = min(n, self.capacity - start)
            self._buf[start : start + first] = block[:first]
            self._buf[: n - first] = block[first:]
            self._write += n
            behind = self._write - self._read
            if behind > self.capacity:
                self.overruns += behind - self.capacity
                self._read = self._write - self.capacity

    def available(self) -> int:
        with self._lock:
            return self._write - self._read

    def read(self, max_frames: int | None = None) -> np.ndarray:
        """Return up to max_frames of the oldest unread frames (all if None)."""
        with self._lock:
            n = self._write - self._read
            if max_frames is not None:
                n = min(n, max_frames)
            start = self._read % self.capacity
            first = min(n, self.capacity - start)
            out = np.concatenate([self._buf[start : start + first], self._buf[: n - first]])
            self._read += n
        return out

    def clear(self) -> None:
        with self._lock:
            self._read = self._write
