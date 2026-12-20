import numpy as np
import pytest

from mozhi.audio.levels import (
    SILENT,
    active_dbfs,
    apply_gain_db,
    rms_dbfs,
    tone_dbfs,
    tone_prominence_db,
)
from mozhi.audio.ringbuffer import RingBuffer
from mozhi.env import parse_env

SR = 48000


def sine(freq, peak_db, seconds=1.0):
    t = np.arange(int(SR * seconds)) / SR
    return (10 ** (peak_db / 20) * np.sin(2 * np.pi * freq * t)).astype(np.float32)


# --- ring buffer
def test_ring_fifo_and_wraparound():
    rb = RingBuffer(10)
    rb.write(np.arange(6))
    assert rb.read(4)[:, 0].tolist() == [0, 1, 2, 3]
    rb.write(np.arange(6, 12))  # wraps
    assert rb.available() == 8
    assert rb.read()[:, 0].tolist() == list(range(4, 12))
    assert rb.overruns == 0


def test_ring_overrun_keeps_newest():
    rb = RingBuffer(5)
    rb.write(np.arange(4))
    rb.write(np.arange(4, 8))
    assert rb.overruns == 3
    assert rb.read()[:, 0].tolist() == [3, 4, 5, 6, 7]


def test_ring_block_larger_than_capacity():
    rb = RingBuffer(4)
    rb.write(np.arange(10))
    assert rb.read()[:, 0].tolist() == [6, 7, 8, 9]


def test_ring_stereo_and_channel_check():
    rb = RingBuffer(8, channels=2)
    rb.write(np.ones((3, 2)))
    assert rb.read().shape == (3, 2)
    with pytest.raises(ValueError):
        rb.write(np.ones((3, 1)))


def test_ring_clear_and_empty_read():
    rb = RingBuffer(8)
    rb.write(np.ones(5))
    rb.clear()
    assert rb.available() == 0
    assert rb.read().shape == (0, 1)


# --- levels
def test_sine_rms_is_peak_minus_3db():
    assert rms_dbfs(sine(440, -20)) == pytest.approx(-23.01, abs=0.05)


def test_silence():
    assert rms_dbfs(np.zeros(100)) == SILENT
    assert rms_dbfs(np.zeros(0)) == SILENT


def test_tone_measured_under_noise():
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(SR * 2) * 0.03).astype(np.float32)  # about -30 dBFS
    x = noise + sine(1000, -40, 2)
    assert tone_dbfs(x, SR, 1000) == pytest.approx(-43.0, abs=1.0)
    assert tone_dbfs(noise, SR, 1000) < -60


def test_active_level_ignores_pauses():
    talk = sine(300, -20, 1)
    x = np.concatenate([talk, np.zeros(SR * 3, np.float32)])
    assert active_dbfs(x, SR, pct=90) > rms_dbfs(x) + 5


def test_gain_restores_ducked_level():
    x = sine(440, -20)
    ducked = x * 0.15
    assert rms_dbfs(apply_gain_db(ducked, 16.48)) == pytest.approx(rms_dbfs(x), abs=0.05)


# --- .env parsing
def test_parse_env():
    text = """
# comment
SARVAM_API_KEY=sk_abc
MOZHI_MIC = Microphone Array
QUOTED="Speakers (Realtek"
EMPTY=
not a line
"""
    assert parse_env(text) == {
        "SARVAM_API_KEY": "sk_abc",
        "MOZHI_MIC": "Microphone Array",
        "QUOTED": "Speakers (Realtek",
        "EMPTY": "",
    }


def test_tone_prominence_separates_tone_from_broadband():
    rng = np.random.default_rng(1)
    # Pink-ish broadband noise standing in for speech, loud
    noise = np.cumsum(rng.standard_normal(SR * 4)).astype(np.float32)
    noise -= np.convolve(noise, np.ones(200) / 200, mode="same")
    noise *= 0.1 / noise.std()
    assert abs(tone_prominence_db(noise, SR, 1300)) < 10
    leaked = noise + sine(1300, -40, 4)
    assert tone_prominence_db(leaked, SR, 1300) > 10
    assert tone_prominence_db(sine(1000, -20, 1), SR, 1000) > 60
