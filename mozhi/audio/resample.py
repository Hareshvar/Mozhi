"""Streaming sample-rate conversion (soxr), mono float32.

A stream converter keeps its filter state between blocks, so audio arriving in
20 ms pieces converts without clicks at the block edges. Used for the mic and
loopback (device rate -> 16 kHz for VAD and STT). TTS audio needs no
resampler: playback streams open at the TTS rate and WASAPI converts.
"""

from __future__ import annotations

import numpy as np
import soxr

from mozhi.audio.levels import to_mono


class StreamResampler:
    def __init__(self, in_rate: int, out_rate: int, quality: str = "HQ"):
        self.in_rate, self.out_rate = int(in_rate), int(out_rate)
        self._passthrough = self.in_rate == self.out_rate
        self._stream = (
            None
            if self._passthrough
            else soxr.ResampleStream(
                self.in_rate, self.out_rate, 1, dtype="float32", quality=quality
            )
        )

    def process(self, block: np.ndarray, last: bool = False) -> np.ndarray:
        """Convert one block (mono, or multi-channel which is averaged to mono)."""
        x = np.ascontiguousarray(to_mono(block), dtype=np.float32)
        if self._passthrough:
            return x
        return self._stream.resample_chunk(x, last=last)


def resample(x: np.ndarray, in_rate: int, out_rate: int) -> np.ndarray:
    """One-shot conversion of a whole buffer."""
    x = np.ascontiguousarray(to_mono(x), dtype=np.float32)
    if in_rate == out_rate:
        return x
    return soxr.resample(x, in_rate, out_rate, quality="HQ").astype(np.float32)


def pcm16_to_float(data: bytes) -> np.ndarray:
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def float_to_pcm16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
