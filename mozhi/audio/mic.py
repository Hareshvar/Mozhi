"""Real-microphone capture, opened by device name.

Mozhi never uses the Windows default mic: with the WhatsApp setup the default
may be CABLE Output (Architecture.md §3.1, §3.6). The audio callback only
copies frames into a RingBuffer; all processing happens elsewhere.
"""

from __future__ import annotations

import logging

import numpy as np
import sounddevice as sd

from mozhi.audio.devices import (
    Endpoint,
    Flow,
    find_endpoint,
    is_bluetooth_handsfree,
    stream_closed,
    stream_opened,
)
from mozhi.audio.ringbuffer import RingBuffer

log = logging.getLogger(__name__)


class MicNotFound(LookupError):
    pass


class MicCapture:
    """Capture mono float32 audio from a named microphone into a ring buffer."""

    def __init__(self, name_part: str, buffer_seconds: float = 30.0, blocksize_ms: int = 20):
        endpoint = find_endpoint(name_part, Flow.CAPTURE)
        if endpoint is None or endpoint.sd_index is None:
            raise MicNotFound(f"No microphone matching {name_part!r}")
        self.endpoint: Endpoint = endpoint
        if is_bluetooth_handsfree(endpoint):
            log.warning("Mic %r is a Bluetooth hands-free endpoint", endpoint.name)
        info = sd.query_devices(endpoint.sd_index)
        self.samplerate = int(info["default_samplerate"])
        self.ring = RingBuffer(int(self.samplerate * buffer_seconds), channels=1)
        self.status_errors = 0
        self._stream = sd.InputStream(
            device=endpoint.sd_index,
            samplerate=self.samplerate,
            channels=1,
            dtype="float32",
            blocksize=int(self.samplerate * blocksize_ms / 1000),
            callback=self._callback,
        )
        # Counted as open from creation: a device re-scan would kill it even before start().
        stream_opened()
        self._closed = False

    def _callback(self, indata: np.ndarray, frames, time_info, status) -> None:
        if status:
            self.status_errors += 1
        self.ring.write(indata)

    def start(self) -> None:
        self._stream.start()
        log.info("Mic started: %s @ %d Hz", self.endpoint.name, self.samplerate)

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            stream_closed()

    def __enter__(self) -> MicCapture:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
