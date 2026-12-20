"""Audio level measurements in dBFS (full scale sine peak = 0 dBFS peak, -3.01 dBFS RMS)."""

from __future__ import annotations

import math

import numpy as np

SILENT = float("-inf")


def to_mono(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return x.mean(axis=1) if x.ndim == 2 else x


def db(value: float) -> float:
    return 20 * math.log10(value) if value > 0 else SILENT


def rms_dbfs(x: np.ndarray) -> float:
    x = to_mono(x)
    if x.size == 0:
        return SILENT
    return db(float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))))


def peak_dbfs(x: np.ndarray) -> float:
    x = to_mono(x)
    return db(float(np.max(np.abs(x)))) if x.size else SILENT


def active_dbfs(x: np.ndarray, samplerate: int, frame_s: float = 0.1, pct: float = 90) -> float:
    """Level of the loud parts: the pct-th percentile of short-frame RMS.

    Speech has pauses, so plain RMS depends on how much the person talked;
    this tracks how loud they were while talking.
    """
    x = to_mono(x)
    n = int(samplerate * frame_s)
    if n <= 0 or x.size < n:
        return SILENT
    frames = x[: x.size // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1))
    return db(float(np.percentile(rms, pct)))


def _spectrum(x: np.ndarray, samplerate: int) -> tuple[np.ndarray, np.ndarray]:
    w = np.hanning(x.size)
    spec = np.abs(np.fft.rfft(x * w)) / (w.sum() / 2)
    return np.fft.rfftfreq(x.size, 1 / samplerate), spec


def _band_dbfs(freqs, spec, freq: float, search_hz: float) -> float:
    band = (freqs >= freq - search_hz) & (freqs <= freq + search_hz)
    peak = float(spec[band].max()) if band.any() else 0.0
    return db(peak / math.sqrt(2))


def tone_dbfs(x: np.ndarray, samplerate: int, freq: float, search_hz: float = 4.0) -> float:
    """RMS level (dBFS) in a narrow band around `freq`, via a Hann-windowed FFT.

    Exact for a tone on its own. Under loud speech the band also holds the
    speech's own energy (about -55 to -65 dBFS for speech at -17 dBFS), so use
    `tone_prominence_db` to decide whether a tone is really there.
    """
    x = to_mono(x)
    if x.size < samplerate // 4:
        return SILENT
    freqs, spec = _spectrum(x, samplerate)
    return _band_dbfs(freqs, spec, freq, search_hz)


NEIGHBOUR_OFFSETS_HZ = (-200, -160, -120, -80, 80, 120, 160, 200)


def tone_prominence_db(
    x: np.ndarray, samplerate: int, freq: float, search_hz: float = 4.0
) -> float:
    """How far the band at `freq` stands above the bands around it, in dB.

    A pure tone sticks out by 20 dB or more; speech or noise alone stays
    within a few dB of its neighbours.
    """
    x = to_mono(x)
    if x.size < samplerate // 4:
        return 0.0
    freqs, spec = _spectrum(x, samplerate)
    level = _band_dbfs(freqs, spec, freq, search_hz)
    around = [_band_dbfs(freqs, spec, freq + off, search_hz) for off in NEIGHBOUR_OFFSETS_HZ]
    around = [a for a in around if a != SILENT]
    if level == SILENT:
        return 0.0
    if not around:
        return float("inf")
    return level - float(np.median(around))


def apply_gain_db(x: np.ndarray, gain_db: float) -> np.ndarray:
    return (np.asarray(x, dtype=np.float32) * np.float32(10 ** (gain_db / 20))).clip(-1.0, 1.0)


def fmt(v: float) -> str:
    return "silent" if v == SILENT else f"{v:6.1f} dBFS"
