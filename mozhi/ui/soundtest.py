"""Setup sound tests and voice previews (Architecture.md §9, step 8 and 9).

- `preview_voice`: a short line in the chosen voice, played in the headphones.
- `test_mic`: record one sentence from the host's mic and show the words
  (proves the mic and speech-to-text work). About ₹0.04.
- `test_cable`: play a tone into CABLE Input while recording CABLE Output,
  and check the level (proves the call app will hear Mozhi). Free.
- `test_headphones`: an English line in the headphones; the host confirms
  they heard it there and not from the laptop speakers.

Nothing is written to disk.
"""

from __future__ import annotations

import asyncio
import logging
import time

import numpy as np

from mozhi.audio.levels import peak_dbfs, rms_dbfs
from mozhi.audio.resample import float_to_pcm16, pcm16_to_float, resample
from mozhi.sarvam.client import TTS_RATE, SarvamClient

log = logging.getLogger(__name__)

PREVIEW_LINES = {
    "en": "Hello! This is how I'll sound in your calls.",
    "ta": "வணக்கம்! உங்கள் அழைப்புகளில் நான் இப்படித்தான் பேசுவேன்.",
    "hi": "नमस्ते! आपकी कॉल में मैं ऐसे बोलूँगा।",
}
HEADPHONE_LINE = (
    "This is Mozhi. If you hear me in your headphones, and not from the laptop, you're all set."
)
CABLE_TONE_HZ = 440.0
CABLE_MIN_DB = -30.0  # the tone goes in at about -12 dBFS


async def _tts(api_key: str, text: str, lang: str, voice: str | None) -> np.ndarray:
    async with SarvamClient(api_key) as client:
        chunks = [pcm16_to_float(c) async for c in client.tts_stream(text, lang, voice, TTS_RATE)]
    return np.concatenate(chunks) if chunks else np.zeros(0, np.float32)


def _play(output: str, audio: np.ndarray) -> None:
    from mozhi.audio.playback import play_clip

    play_clip(output, audio, TTS_RATE, blocking=True)


def preview_voice(api_key: str, lang: str, voice: str | None, output: str) -> dict:
    audio = asyncio.run(_tts(api_key, PREVIEW_LINES[lang], lang, voice))
    _play(output, audio)
    return {"ok": True, "seconds": round(len(audio) / TTS_RATE, 1)}


def test_headphones(api_key: str, output: str, voice: str | None) -> dict:
    audio = asyncio.run(_tts(api_key, HEADPHONE_LINE, "en", voice))
    _play(output, audio)
    return {"ok": True}


def _record(mic_name: str, seconds: float) -> tuple[np.ndarray, int]:
    from mozhi.audio.mic import MicCapture

    with MicCapture(mic_name) as mic:
        time.sleep(seconds)
        audio = mic.ring.read()
    return audio.reshape(-1), mic.samplerate


async def _transcribe(api_key: str, audio16k: np.ndarray, lang: str) -> str:
    async with SarvamClient(api_key) as client:
        session = client.stt_session(lang, "transcribe")
        try:
            await session.open()
            await session.speech_start()
            await session.send_audio(float_to_pcm16(audio16k))
            return (await session.finish()).strip()
        finally:
            await session.close()


def test_mic(api_key: str, mic_name: str, lang: str, seconds: float = 5.0) -> dict:
    audio, sr = _record(mic_name, seconds)
    level = rms_dbfs(audio) if audio.size else float("-inf")
    peak = peak_dbfs(audio) if audio.size else float("-inf")
    if not audio.size or peak < -45:
        return {"ok": False, "text": "", "level_db": _num(level), "reason": "quiet"}
    text = asyncio.run(_transcribe(api_key, resample(audio, sr, 16000), lang))
    return {"ok": bool(text), "text": text, "level_db": _num(level)}


def test_cable() -> dict:
    from mozhi.audio.devices import CABLE_INPUT, CABLE_OUTPUT
    from mozhi.audio.mic import MicCapture
    from mozhi.audio.playback import PlaybackStream

    sr = 48000
    t = np.arange(sr) / sr
    tone = (0.25 * np.sin(2 * np.pi * CABLE_TONE_HZ * t) * np.hanning(sr) ** 0.1).astype(np.float32)
    # Playback first: opening it looks devices up, which may restart PortAudio.
    with PlaybackStream(CABLE_INPUT, samplerate=sr) as out, MicCapture(CABLE_OUTPUT) as rec:
        time.sleep(0.2)
        rec.ring.read()
        out.enqueue(tone)
        out.wait_idle(3.0)
        time.sleep(0.2)
        audio = rec.ring.read().reshape(-1)
    level = rms_dbfs(audio) if audio.size else float("-inf")
    return {"ok": level > CABLE_MIN_DB, "level_db": _num(level)}


def _num(x: float) -> float | None:
    return round(x, 1) if np.isfinite(x) else None
