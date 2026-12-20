"""Sounds Mozhi plays into the call (Architecture.md §6.3).

The "Translating…" tone: a short, soft pip played into `CABLE Input` when the
host stops talking, so the other person (who can't see Mozhi's screen) knows a
translation is on the way. It can be turned off in Settings.
"""

from __future__ import annotations

import numpy as np

TONE_S = 0.15
TONE_HZ = 660.0
TONE_LEVEL = 0.06  # about -24 dBFS: soft, under the voice level


def translating_tone(samplerate: int, seconds: float = TONE_S) -> np.ndarray:
    """A sine pip with a smooth (Hann) rise and fall, so it never clicks."""
    n = int(samplerate * seconds)
    t = np.arange(n) / samplerate
    return (np.sin(2 * np.pi * TONE_HZ * t) * np.hanning(n) * TONE_LEVEL).astype(np.float32)
