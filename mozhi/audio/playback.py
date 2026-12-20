"""Playback to a named output device (CABLE Input, headphones).

`PlaybackStream` keeps one output stream open and plays whatever is queued
into it, silence otherwise: Phase 2 streams TTS chunks into it as they
arrive. `play_clip` is a one-shot helper for tests and cues.

Mono input is copied to every channel. WASAPI auto-conversion lets the stream
run at any sample rate the caller chooses; the device mixes at its own rate.
"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np
import sounddevice as sd

from mozhi.audio.devices import Endpoint, Flow, find_endpoint, stream_closed, stream_opened
from mozhi.audio.ringbuffer import RingBuffer

log = logging.getLogger(__name__)


class OutputNotFound(LookupError):
    pass


def resolve_output(name_part: str) -> Endpoint:
    endpoint = find_endpoint(name_part, Flow.RENDER)
    if endpoint is None or endpoint.sd_index is None:
        raise OutputNotFound(f"No output device matching {name_part!r}")
    return endpoint


def _wasapi_auto_convert():
    return sd.WasapiSettings(auto_convert=True)


class PlaybackStream:
    def __init__(
        self,
        name_part: str,
        samplerate: int = 48000,
        buffer_seconds: float = 60.0,
        blocksize_ms: int = 20,
    ):
        self.endpoint = resolve_output(name_part)
        self.samplerate = samplerate
        self.ring = RingBuffer(int(samplerate * buffer_seconds), channels=1)
        self.underruns = 0
        # perf_counter() of the last change from silence to sound, for latency logs
        self.play_start_time = 0.0
        # perf_counter() of the last block that held sound (the echo gate's tail starts here)
        self.last_sound_time = 0.0
        self._playing = False
        self._idle = threading.Event()
        self._idle.set()
        channels = min(2, sd.query_devices(self.endpoint.sd_index)["max_output_channels"])
        self._stream = sd.OutputStream(
            device=self.endpoint.sd_index,
            samplerate=samplerate,
            channels=channels,
            dtype="float32",
            blocksize=int(samplerate * blocksize_ms / 1000),
            callback=self._callback,
            extra_settings=_wasapi_auto_convert(),
        )
        # Counted as open from creation: a device re-scan would kill it even before start().
        stream_opened()
        self._closed = False

    def _callback(self, outdata: np.ndarray, frames, time_info, status) -> None:
        if status.output_underflow:
            self.underruns += 1
        block = self.ring.read(frames)
        n = len(block)
        outdata[:n] = block  # mono column broadcasts to every channel
        outdata[n:] = 0
        if n:
            now = time.perf_counter()
            self.last_sound_time = now
            if not self._playing:
                self.play_start_time = now
        self._playing = n == frames
        if n < frames:
            self._idle.set()

    def enqueue(self, audio: np.ndarray) -> None:
        """Queue mono float32 audio at the stream's sample rate."""
        audio = np.asarray(audio, dtype=np.float32)
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        if audio.size:
            self._idle.clear()
            self.ring.write(audio)

    def queued_seconds(self) -> float:
        return self.ring.available() / self.samplerate

    def wait_idle(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    def clear(self) -> None:
        self.ring.clear()

    def start(self) -> None:
        self._stream.start()

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            stream_closed()

    def __enter__(self) -> PlaybackStream:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


def play_clip(name_part: str, audio: np.ndarray, samplerate: int, blocking: bool = True) -> None:
    """Play one buffer (mono or stereo float32) on a named output device."""
    endpoint = resolve_output(name_part)
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim == 1:
        audio = np.column_stack([audio, audio])
    sd.play(
        audio,
        samplerate,
        device=endpoint.sd_index,
        blocking=blocking,
        extra_settings=_wasapi_auto_convert(),
    )
