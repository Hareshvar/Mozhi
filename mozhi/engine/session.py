"""A call: both directions running together, the transcript and the metrics.

    outgoing: real mic -> VAD -> STT (-> Translate) -> TTS -> CABLE Input (the call's mic)
    incoming: process loopback (everything but Mozhi) -> echo gate -> VAD
              -> STT-translate (-> Translate) -> TTS -> headphones

Architecture.md §3, §5. The echo gate silences the incoming capture while the
outgoing voice plays into the call, plus a 1 s tail; the echo text check drops
anything that still comes back. With wired headphones that share the laptop
speakers' endpoint, the call apps are turned down to 15% and the capture is
boosted by +16.5 dB (§3.4); both are put back when the call ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from mozhi.engine.gating import ECHO_TAIL_S, EchoGate, EchoTextFilter, GatedSource
from mozhi.engine.pipeline import Pipeline, RingSource, Turn, summarize
from mozhi.engine.routing import LANGUAGE_NAMES, plan
from mozhi.sarvam.client import TTS_RATE, SarvamClient
from mozhi.storage.calls import CallRecord

log = logging.getLogger(__name__)

LOOPBACK_RATE = 48000
DUCK_SCALAR = 0.15
DUCK_GAIN_DB = 20 * math.log10(1 / DUCK_SCALAR)  # +16.5 dB
MONITOR_S = 2.0


def _in_com_thread(fn):
    """Run fn on a worker thread with COM set up (Windows audio session calls need it)."""

    def run():
        import comtypes

        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            return fn()
        finally:
            comtypes.CoUninitialize()

    return asyncio.to_thread(run)


@dataclass
class CallConfig:
    you_speak: str = "en"
    they_speak: str = "ta"
    mic: str = ""  # device names (or unique parts of them)
    headphones: str = ""
    laptop_speakers: str = ""
    voices: dict[str, str | None] = field(default_factory=dict)  # language -> Bulbul voice
    caption_stt: bool = True  # transcribe the other side's words for captions (extra STT cost)
    queue_cap_s: float = 30.0
    echo_tail_s: float = ECHO_TAIL_S
    echo_text_check: bool = True


class LoopbackSource:
    """Reads the process-loopback ring buffer (stereo; the pipeline downmixes)."""

    def __init__(self, ring, samplerate: int):
        self.ring = ring
        self.samplerate = samplerate

    def read(self):
        return self.ring.read()


class CallSession:
    def __init__(
        self,
        cfg: CallConfig,
        client: SarvamClient,
        on_event: Callable[[str, str, dict], None] | None = None,
        record_root: Path | None = None,
    ):
        """on_event(side, kind, data): side is "you" (outgoing) or "them" (incoming)."""
        self.cfg = cfg
        self.client = client
        self._on_event = on_event or (lambda side, kind, data: None)
        self._record_root = record_root
        self._stop = asyncio.Event()
        self.outgoing_dir, self.incoming_dir = plan(cfg.you_speak, cfg.they_speak)
        self.echo_filter = EchoTextFilter()
        self.wired = False
        self.warnings: list[str] = []
        self.record: CallRecord | None = None
        self.outgoing: Pipeline | None = None
        self.incoming: Pipeline | None = None
        self._ducked: dict = {}
        self._devices: list = []  # opened audio objects, closed in reverse
        self._gated: GatedSource | None = None
        self.started_at: datetime | None = None

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, side: str, kind: str, **data) -> None:
        try:
            self._on_event(side, kind, data)
        except Exception:  # noqa: BLE001
            log.exception("session event callback failed")

    def _warn(self, text: str) -> None:
        self.warnings.append(text)
        log.warning(text)
        self._emit("call", "warning", text=text)

    # ---- devices ----

    def _open_devices(self):
        from mozhi.audio.devices import CABLE_INPUT, Flow, find_endpoint, get_mute, same_endpoint
        from mozhi.audio.mic import MicCapture
        from mozhi.audio.playback import PlaybackStream
        from mozhi.audio.process_loopback import ProcessLoopbackCapture
        from mozhi.audio.ringbuffer import RingBuffer

        cfg = self.cfg
        mic = MicCapture(cfg.mic)
        self._devices.append(mic)
        cable = PlaybackStream(CABLE_INPUT, samplerate=TTS_RATE)
        self._devices.append(cable)
        phones = PlaybackStream(cfg.headphones, samplerate=TTS_RATE)
        self._devices.append(phones)

        speakers = find_endpoint(cfg.laptop_speakers, Flow.RENDER) if cfg.laptop_speakers else None
        if speakers is None:
            self._warn("Laptop speakers not found; can't check they are muted.")
        elif same_endpoint(speakers, phones.endpoint):
            self.wired = True
            self._warn(
                "With wired headphones you'll hear the other person faintly under the "
                "translation. Use Bluetooth or USB headphones to hear only the translation."
            )
        elif not get_mute(speakers.id):
            self._warn(
                "Your laptop speakers are on. The other person's voice may be heard in the room."
            )

        ring = RingBuffer(LOOPBACK_RATE * 30, channels=2)
        loopback = ProcessLoopbackCapture(
            os.getpid(), samplerate=LOOPBACK_RATE, channels=2, ring=ring
        )
        gate = EchoGate(cable, tail_s=cfg.echo_tail_s)
        self._gated = GatedSource(
            LoopbackSource(ring, LOOPBACK_RATE), gate, gain_db=DUCK_GAIN_DB if self.wired else 0.0
        )
        return mic, cable, phones, loopback

    def _close_devices(self) -> None:
        for device in reversed(self._devices):
            with contextlib.suppress(Exception):
                device.stop()
        self._devices = []

    def _duck_call_apps(self) -> None:
        """Wired fallback: turn every call app down to 15% (new sessions included)."""
        from mozhi.audio.sessions import CALL_APPS, set_app_volume

        for app in CALL_APPS:  # process names
            previous = set_app_volume(app, DUCK_SCALAR)
            for key, value in previous.items():
                self._ducked.setdefault(key, value)  # keep the volume from before Mozhi

    def _restore_call_apps(self) -> None:
        if not self._ducked:
            return
        from mozhi.audio.sessions import restore_app_volume

        restored = restore_app_volume(self._ducked)
        log.info("restored %d call-app volumes", restored)
        self._ducked = {}

    async def _monitor(self) -> None:
        while not self._stop.is_set():
            if self.wired:
                with contextlib.suppress(Exception):
                    await _in_com_thread(self._duck_call_apps)
            await asyncio.sleep(MONITOR_S)

    # ---- events, transcript, metrics ----

    def _side_handler(self, side: str):
        direction = self.outgoing_dir if side == "you" else self.incoming_dir

        def handle(kind: str, data: dict) -> None:
            if side == "you" and kind == "text":
                self.echo_filter.remember(data.get("source", ""))
            if kind == "turn_done" and self.record is not None:
                self.record.add_turn(
                    "You" if side == "you" else "Them",
                    direction.source,
                    direction.target,
                    data.get("wall_start", 0.0),
                    data.get("source_text", ""),
                    data.get("target_text", ""),
                    dropped=data.get("dropped", ""),
                    error=data.get("error", ""),
                )
                self._write_metrics()
            self._emit(side, kind, **data)

        return handle

    def _echo_check(self, turn: Turn) -> str | None:
        score = self.echo_filter.match(turn.target_text)
        if score >= self.echo_filter.threshold:
            log.info(
                "turn %d dropped as echo (similarity %.2f): %s", turn.index, score, turn.target_text
            )
            return "echo"
        return None

    def metrics(self) -> dict:
        def side(p: Pipeline | None) -> dict:
            if p is None:
                return {}
            return {
                "direction": p.label,
                "summary": summarize(p.turns),
                "dropped_echo": sum(1 for t in p.turns if t.dropped == "echo"),
                "missed": sum(1 for t in p.turns if t.dropped == "missed"),
                "turns": [t.metrics() for t in p.turns],
            }

        return {
            "started": self.started_at.isoformat(timespec="seconds") if self.started_at else None,
            "languages": {"you_speak": self.cfg.you_speak, "they_speak": self.cfg.they_speak},
            "devices": {
                "mic": self.cfg.mic,
                "headphones": self.cfg.headphones,
                "laptop_speakers": self.cfg.laptop_speakers,
            },
            "wired_fallback": self.wired,
            "warnings": self.warnings,
            "incoming_gated_s": round(self._gated.gated_seconds, 1) if self._gated else 0.0,
            "usage": self.client.usage.as_dict(),
            "outgoing": side(self.outgoing),
            "incoming": side(self.incoming),
        }

    def _write_metrics(self) -> None:
        if self.record is not None:
            try:
                self.record.write_metrics(self.metrics())
            except OSError as exc:
                log.warning("could not write metrics: %s", exc)

    # ---- run ----

    async def run(self) -> None:
        cfg = self.cfg
        try:
            mic, cable, phones, loopback = self._open_devices()
        except Exception:
            self._close_devices()  # whatever opened before the failure
            raise
        self.started_at = datetime.now()
        self.record = CallRecord(cfg.you_speak, cfg.they_speak, self.started_at, self._record_root)
        self.outgoing = Pipeline(
            self.outgoing_dir,
            self.client,
            RingSource(mic),
            [cable],
            voice=cfg.voices.get(cfg.they_speak),
            on_event=self._side_handler("you"),
        )
        self.incoming = Pipeline(
            self.incoming_dir,
            self.client,
            self._gated,
            [phones],
            voice=cfg.voices.get(cfg.you_speak),
            on_event=self._side_handler("them"),
            caption_stt=cfg.caption_stt,
            max_backlog_s=cfg.queue_cap_s,
            turn_filter=self._echo_check if cfg.echo_text_check else None,
        )
        tasks: list[asyncio.Task] = []
        try:
            if self.wired:
                await _in_com_thread(self._duck_call_apps)
            cable.start()
            phones.start()
            mic.start()
            await asyncio.to_thread(loopback.start)
            self._devices.append(loopback)
            self._emit("call", "started", folder=str(self.record.dir), wired=self.wired)
            tasks = [
                asyncio.create_task(self.outgoing.run(), name="outgoing"),
                asyncio.create_task(self.incoming.run(), name="incoming"),
                asyncio.create_task(self._monitor(), name="monitor"),
            ]
            stop_wait = asyncio.create_task(self._stop.wait())
            await asyncio.wait([stop_wait, tasks[0], tasks[1]], return_when=asyncio.FIRST_COMPLETED)
            stop_wait.cancel()
        finally:
            self._stop.set()
            for p in (self.outgoing, self.incoming):
                p.stop()
            if tasks:
                await asyncio.wait(tasks, timeout=5)
                for t in tasks:
                    t.cancel()
            self._close_devices()
            with contextlib.suppress(Exception):
                await _in_com_thread(self._restore_call_apps)
            fatal = (self.outgoing.fatal or self.incoming.fatal) if self.outgoing else None
            if self.record is not None:
                self.record.end()
                self._write_metrics()
            self._emit(
                "call",
                "ended",
                folder=str(self.record.dir) if self.record else "",
                fatal=str(fatal) if fatal else "",
                ended=time.time(),
            )


def describe(cfg: CallConfig) -> str:
    out, inc = plan(cfg.you_speak, cfg.they_speak)
    return (
        f"You speak {LANGUAGE_NAMES[cfg.you_speak]}, they speak {LANGUAGE_NAMES[cfg.they_speak]}.\n"
        f"  You -> them: {out.describe()}\n  Them -> you: {inc.describe()}"
    )
