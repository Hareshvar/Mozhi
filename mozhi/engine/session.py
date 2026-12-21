"""A call: both directions running together, the transcript and the metrics.

    outgoing: real mic -> VAD -> STT (-> Translate) -> TTS -> CABLE Input (the call's mic)
    incoming: process loopback (everything but Mozhi) -> echo gate -> VAD
              -> STT-translate (-> Translate) -> TTS -> headphones

Architecture.md §3, §5, §7. Phase 4 adds:
- **Pause** (F9): the outgoing side stops listening, drops anything queued and
  sends nothing into the call. The incoming side keeps translating.
- **Echo-aware gate:** the incoming capture is silenced during Mozhi's outgoing
  voice only while echo is actually detected (gating.EchoAwareGate).
- **Offline and pass-through** (F21): a stalled or failing Sarvam call, or a
  missed heartbeat, switches both sides to pass-through (mic straight into the
  call, call audio straight to the headphones). A background probe with
  backoff switches back when Sarvam answers again.
- **Device monitor** (1 s): headphones unplugged -> translation pauses, never
  falls back to the speakers; laptop speakers unmuted -> warning with a
  one-click mute; "Listening to" apps; the call app's own mic and speaker,
  inferred from its audio sessions.
- **"Translating…" tone** into the call when the host stops talking (F13).

With wired headphones that share the laptop speakers' endpoint, the call apps
are turned down to 15% and the capture is boosted by +16.5 dB (§3.4); both are
put back when the call ends.

Events go to on_event(side, kind, data): side "you" and "them" carry the
pipelines' events; side "call" carries status, warning, warning_cleared,
listening_to, echo, started and ended.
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

from mozhi.engine.gating import (
    ECHO_TAIL_S,
    GATE_AUTO,
    EchoAwareGate,
    EchoGate,
    EchoTextFilter,
    Envelope,
    GatedSource,
    OutgoingTap,
)
from mozhi.engine.pipeline import (
    PASSTHROUGH,
    PAUSED,
    TRANSLATING,
    Pipeline,
    RingSource,
    Turn,
    summarize,
)
from mozhi.engine.routing import LANGUAGE_NAMES, plan
from mozhi.sarvam.client import TTS_RATE, SarvamClient
from mozhi.storage.calls import CallRecord

log = logging.getLogger(__name__)

LOOPBACK_RATE = 48000
DUCK_SCALAR = 0.15
DUCK_GAIN_DB = 20 * math.log10(1 / DUCK_SCALAR)  # +16.5 dB
MONITOR_S = 1.0  # device monitor and "Listening to" scan
WATCH_S = 0.25  # service watch and status
HEARTBEAT_S = 10.0  # free reachability check while online
RETRY_DELAYS_S = (1.0, 2.0, 4.0, 8.0, 15.0)  # offline: probe again after these, then every 15 s
PREROLL_S = 0.3

# Status values shown in the live window's pill.
LISTENING, WORKING, ST_PAUSED, OFFLINE, NO_HEADPHONES = (
    "listening",
    "translating",
    "paused",
    "offline",
    "headphones",
)

WIRED_TEXT = (
    "With wired headphones you'll hear the other person faintly under the translation. "
    "Use Bluetooth or USB headphones to hear only the translation."
)
SPEAKERS_ON_TEXT = "Your laptop speakers are on. The other person's voice may be heard in the room."
ECHO_TEXT = (
    "Echo from their side: ask them to lower the speaker volume or use earphones. "
    "Mozhi is ignoring their audio while your translation plays."
)
OFFLINE_TEXT = (
    "Offline: Sarvam can't be reached. You're both hearing each other untranslated "
    "until it's back. Mozhi keeps trying."
)
HEADPHONES_LOST_TEXT = (
    "Your headphones disconnected. Translation is paused until you reconnect them. "
    "Mozhi won't switch to the laptop speakers."
)
HEADPHONES_REOPEN_FAILED = (
    "Your headphones are back, but Mozhi couldn't reopen them. End the call and start again."
)


def _in_com_thread(fn):
    """Run fn on a worker thread with COM set up (Windows audio session calls need it)."""

    def run():
        from mozhi.audio.com import com_initialized

        with com_initialized():
            return fn()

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
    echo_gate: str = GATE_AUTO  # auto | always | never
    translating_tone: bool = True
    heartbeat_s: float = HEARTBEAT_S
    device_monitor: bool = True
    switch_defaults: bool = (
        True  # Windows defaults -> laptop speakers / CABLE Output during the call
    )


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
        self.cfg = cfg
        self.client = client
        self._on_event = on_event or (lambda side, kind, data: None)
        self._record_root = record_root
        self._stop = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.outgoing_dir, self.incoming_dir = plan(cfg.you_speak, cfg.they_speak)
        self.echo_filter = EchoTextFilter()
        self.wired = False
        self.warnings: list[str] = []  # every warning text shown, for the metrics
        self.active_warnings: dict[str, dict] = {}  # id -> {text, action, level}
        self.record: CallRecord | None = None
        self.outgoing: Pipeline | None = None
        self.incoming: Pipeline | None = None
        self._ducked: dict = {}
        self._devices: list = []  # opened audio objects, closed in reverse
        self._gated: GatedSource | None = None
        self.tap: OutgoingTap | None = None
        self.gate: EchoAwareGate | None = None
        self._cable = None
        self._phones = None
        self._speakers_id: str | None = None
        self._phones_id: str | None = None
        self._cable_out_id: str | None = None
        self._switched_defaults: list = []
        self.started_at: datetime | None = None
        # state
        self.user_paused = False
        self.online = True
        self.headphones_ok = True
        self.status = LISTENING
        self.listening_to: list[str] = []
        self.offline_periods: list[dict] = []
        self._offline_since = 0.0
        self._recovering: asyncio.Task | None = None
        self._tone = None

    # ---- control (thread-safe: the UI calls these from its own thread) ----

    def stop(self) -> None:
        self._call_soon(self._stop.set)

    def pause(self) -> None:
        self._call_soon(self._set_user_paused, True)

    def resume(self) -> None:
        self._call_soon(self._set_user_paused, False)

    def mute_speakers(self) -> None:
        self._call_soon(lambda: asyncio.ensure_future(self._mute_speakers()))

    def _call_soon(self, fn, *args) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            fn(*args)
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            fn(*args)
        else:
            loop.call_soon_threadsafe(fn, *args)

    # ---- events and warnings ----

    def _emit(self, side: str, kind: str, **data) -> None:
        try:
            self._on_event(side, kind, data)
        except Exception:  # noqa: BLE001
            log.exception("session event callback failed")

    def _warn(self, wid: str, text: str, action: str = "", level: str = "warn") -> None:
        if wid in self.active_warnings and self.active_warnings[wid]["text"] == text:
            return
        self.active_warnings[wid] = {"text": text, "action": action, "level": level}
        if text not in self.warnings:
            self.warnings.append(text)
        log.warning("%s: %s", wid, text)
        self._emit("call", "warning", id=wid, text=text, action=action, level=level)

    def _clear_warning(self, wid: str) -> None:
        if self.active_warnings.pop(wid, None) is not None:
            log.info("warning cleared: %s", wid)
            self._emit("call", "warning_cleared", id=wid)

    def _update_status(self) -> None:
        if not self.headphones_ok:
            status = NO_HEADPHONES
        elif not self.online:
            status = OFFLINE
        elif self.user_paused:
            status = ST_PAUSED
        elif self._busy():
            status = WORKING
        else:
            status = LISTENING
        if status != self.status:
            self.status = status
            self._emit("call", "status", status=status)

    def _busy(self) -> bool:
        for p in (self.outgoing, self.incoming):
            if p is not None and (p._pending or any(s.queued_seconds() > 0 for s in p.sinks)):
                return True
        return False

    # ---- modes ----

    def _apply_modes(self) -> None:
        """Set each pipeline's mode from the current state."""
        if self.outgoing is None or self.incoming is None:
            return
        if not self.headphones_ok:
            out_mode = inc_mode = PAUSED
        elif not self.online:
            out_mode = PAUSED if self.user_paused else PASSTHROUGH
            inc_mode = PASSTHROUGH
        else:
            out_mode = PAUSED if self.user_paused else TRANSLATING
            inc_mode = TRANSLATING
        self.outgoing.set_mode(out_mode)
        self.incoming.set_mode(inc_mode)
        if self.gate is not None:
            self.gate.enabled = inc_mode == TRANSLATING
        self._update_status()

    def _set_user_paused(self, paused: bool) -> None:
        if paused == self.user_paused:
            return
        self.user_paused = paused
        log.info("host %s translation", "paused" if paused else "resumed")
        self._apply_modes()

    # ---- devices ----

    def _open_devices(self):
        from mozhi.audio.devices import CABLE_INPUT, Flow, find_endpoint, get_mute, same_endpoint
        from mozhi.audio.mic import MicCapture
        from mozhi.audio.playback import PlaybackStream
        from mozhi.audio.process_loopback import ProcessLoopbackCapture
        from mozhi.audio.ringbuffer import RingBuffer

        cfg = self.cfg
        # Playback first: opening it looks devices up, which may restart PortAudio.
        cable = PlaybackStream(CABLE_INPUT, samplerate=TTS_RATE)
        self._devices.append(cable)
        phones = PlaybackStream(cfg.headphones, samplerate=TTS_RATE)
        self._devices.append(phones)
        mic = MicCapture(cfg.mic)
        self._devices.append(mic)
        self._cable, self._phones = cable, phones
        self._phones_id = phones.endpoint.id
        from mozhi.audio.devices import find_cable, list_endpoints

        _, cable_out = find_cable(list_endpoints(refresh=False))
        self._cable_out_id = cable_out.id if cable_out else None

        speakers = find_endpoint(cfg.laptop_speakers, Flow.RENDER) if cfg.laptop_speakers else None
        if speakers is None:
            self._warn("speakers_missing", "Laptop speakers not found; can't check they are muted.")
        elif same_endpoint(speakers, phones.endpoint):
            self.wired = True
            self._warn("wired", WIRED_TEXT, level="info")
        else:
            self._speakers_id = speakers.id
            if not get_mute(speakers.id):
                self._warn("speakers_on", SPEAKERS_ON_TEXT, action="mute_speakers")

        ring = RingBuffer(LOOPBACK_RATE * 30, channels=2)
        loopback = ProcessLoopbackCapture(
            os.getpid(), samplerate=LOOPBACK_RATE, channels=2, ring=ring
        )
        self.tap = OutgoingTap(cable)
        incoming_env = Envelope()
        self.gate = EchoAwareGate(
            EchoGate(self.tap, tail_s=cfg.echo_tail_s),
            self.tap,
            incoming_env,
            mode=cfg.echo_gate,
            on_change=self._echo_changed,
        )
        self._gated = GatedSource(
            LoopbackSource(ring, LOOPBACK_RATE),
            self.gate,
            gain_db=DUCK_GAIN_DB if self.wired else 0.0,
            envelope=incoming_env,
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

    async def _switch_defaults(self) -> None:
        """Call apps on "Default" go to the muted speakers and hear CABLE Output."""
        from mozhi.audio.defaults import switch

        try:
            self._switched_defaults = await _in_com_thread(
                lambda: switch(self._speakers_id, self._cable_out_id)
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("could not switch the default devices: %s", exc)

    async def _mute_speakers(self) -> None:
        from mozhi.audio.devices import set_mute

        if self._speakers_id:
            try:
                await _in_com_thread(lambda: set_mute(self._speakers_id, True))
                self._clear_warning("speakers_on")
            except Exception as exc:  # noqa: BLE001
                log.warning("could not mute the speakers: %s", exc)

    def _scan_devices(self) -> dict:
        """One monitor pass (runs on a COM worker thread)."""
        from mozhi.audio.devices import endpoint_active, get_mute
        from mozhi.audio.sessions import (
            list_sessions,
            listening_to,
            own_process_tree,
            scan_call_app_audio,
        )

        own = own_process_tree()
        result: dict = {}
        if self._phones_id:
            result["headphones"] = endpoint_active(self._phones_id)
        if self._speakers_id:
            with contextlib.suppress(Exception):
                result["speakers_muted"] = get_mute(self._speakers_id)
        with contextlib.suppress(Exception):
            result["listening_to"] = listening_to(list_sessions(), own)
        with contextlib.suppress(Exception):
            result["call_app_audio"] = scan_call_app_audio(own)
        if self.wired:
            with contextlib.suppress(Exception):
                self._duck_call_apps()
        return result

    async def _monitor(self) -> None:
        from mozhi.audio.sessions import call_app_problems

        call_app_warnings: set[str] = set()
        while not self._stop.is_set():
            try:
                scan = await _in_com_thread(self._scan_devices)
            except Exception as exc:  # noqa: BLE001
                log.debug("device scan failed: %s", exc)
                scan = {}
            if "headphones" in scan:
                await self._headphones_seen(scan["headphones"])
            if "speakers_muted" in scan:
                if scan["speakers_muted"]:
                    self._clear_warning("speakers_on")
                else:
                    self._warn("speakers_on", SPEAKERS_ON_TEXT, action="mute_speakers")
            if "listening_to" in scan and scan["listening_to"] != self.listening_to:
                self.listening_to = scan["listening_to"]
                self._emit("call", "listening_to", apps=self.listening_to)
            if "call_app_audio" in scan:
                own = None if self.wired or self._phones is None else self._phones.endpoint.name
                found = dict(call_app_problems(scan["call_app_audio"], headphones=own))
                for wid, text in found.items():
                    self._warn(wid, text, level="block" if "_mic:" in wid else "warn")
                for wid in call_app_warnings - set(found):
                    self._clear_warning(wid)
                call_app_warnings = set(found)
            await asyncio.sleep(MONITOR_S)

    async def _headphones_seen(self, present: bool) -> None:
        if present == self.headphones_ok:
            return
        if not present:
            self.headphones_ok = False
            self._warn("headphones_lost", HEADPHONES_LOST_TEXT, level="block")
            self._apply_modes()
            return
        # Back: the old stream died with the device, so open a new one.
        from mozhi.audio.playback import PlaybackStream

        try:
            phones = await asyncio.to_thread(
                PlaybackStream, self.cfg.headphones, samplerate=TTS_RATE
            )
            phones.start()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not reopen the headphones: %s", exc)
            self._warn("headphones_lost", HEADPHONES_REOPEN_FAILED, level="block")
            return
        old, self._phones = self._phones, phones
        with contextlib.suppress(Exception):
            old.stop()
        self._devices = [phones if d is old else d for d in self._devices]
        if self.incoming is not None:
            self.incoming.sinks = [phones]
        self.headphones_ok = True
        self._clear_warning("headphones_lost")
        self._apply_modes()

    # ---- echo ----

    def _echo_changed(self, active: bool, score: float) -> None:
        log.info("echo gate %s (score %.2f)", "on" if active else "off", score)
        self._emit("call", "echo", active=active, score=round(score, 2))
        if active:
            self._warn("echo", ECHO_TEXT)
        else:
            self._clear_warning("echo")

    def _echo_check(self, turn: Turn) -> str | None:
        if self.tap is not None:
            end = turn.t_vad_end or time.perf_counter()
            turn.overlapped = self.tap.overlaps(turn.t_speech_start - PREROLL_S, end)
        score = self.echo_filter.match(turn.target_text)
        if self.echo_filter.is_echo(turn.target_text, overlapped=turn.overlapped):
            log.info(
                "turn %d dropped as echo (similarity %.2f, overlapped %s): %s",
                turn.index,
                score,
                turn.overlapped,
                turn.target_text,
            )
            return "echo"
        return None

    # ---- service: offline detection, pass-through, recovery ----

    def _on_failure(self, data: dict) -> None:
        if data.get("retryable"):
            self._go_offline(f"error: {data.get('error', '')[:120]}")

    def _go_offline(self, reason: str) -> None:
        if not self.online or self._stop.is_set():
            return
        self.online = False
        self._offline_since = time.perf_counter()
        log.warning("Sarvam offline (%s); pass-through on", reason)
        self.offline_periods.append({"started": time.time(), "reason": reason, "seconds": None})
        self._warn("offline", OFFLINE_TEXT, level="block")
        self._apply_modes()
        if self._recovering is None or self._recovering.done():
            self._recovering = asyncio.ensure_future(self._recover())

    async def _service_up(self) -> bool:
        """Sarvam answers and a speech-to-text socket opens (both free)."""
        if not await self.client.probe(timeout=2.0):
            return False
        try:
            await asyncio.wait_for(self.client.stt_reachable(self.cfg.you_speak), 3.0)
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("recovery probe failed: %s", exc)
            return False

    async def _recover(self) -> None:
        attempt = 0
        while not self._stop.is_set() and not self.online:
            delay = RETRY_DELAYS_S[min(attempt, len(RETRY_DELAYS_S) - 1)]
            attempt += 1
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), delay)
            if self._stop.is_set():
                return
            if await self._service_up():
                seconds = time.perf_counter() - self._offline_since
                log.info("Sarvam back after %.1f s; translating again", seconds)
                if self.offline_periods:
                    self.offline_periods[-1]["seconds"] = round(seconds, 1)
                self.online = True
                self._clear_warning("offline")
                self._apply_modes()

    async def _watch(self) -> None:
        """Stalls, heartbeat, echo judging and the status pill."""
        last_beat = time.perf_counter()
        while not self._stop.is_set():
            now = time.perf_counter()
            if self.online:
                for p in (self.outgoing, self.incoming):
                    reason = p.stalled(now) if p is not None else ""
                    if reason:
                        self._go_offline(f"{p.label}: {reason}")
                        break
            if self.online and now - last_beat >= self.cfg.heartbeat_s:
                last_beat = now
                if not await self.client.probe(timeout=2.0):
                    self._go_offline("heartbeat missed")
            if self.gate is not None:
                for result in self.gate.poll():
                    log.info("echo check: %s", result)
            self._update_status()
            await asyncio.sleep(WATCH_S)

    # ---- events, transcript, metrics ----

    def _side_handler(self, side: str):
        direction = self.outgoing_dir if side == "you" else self.incoming_dir

        def handle(kind: str, data: dict) -> None:
            if side == "you" and kind == "text":
                self.echo_filter.remember(data.get("source", ""))
            if side == "you" and kind == "speech_end":
                self._play_tone()
            if kind == "turn_failed":
                self._on_failure(data)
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
            if kind in ("speech_end", "turn_done", "voice_start"):
                self._update_status()

        return handle

    def _play_tone(self) -> None:
        """The soft "Translating…" pip into the call, if nothing else is playing there."""
        if not self.cfg.translating_tone or self._cable is None or self.user_paused:
            return
        if self.outgoing is None or self.outgoing.mode != TRANSLATING:
            return
        if self._cable.queued_seconds() > 0:
            return  # the other person is already hearing a translation
        if self._tone is None:
            from mozhi.features.cues import translating_tone

            self._tone = translating_tone(TTS_RATE)
        self._cable.enqueue(self._tone)

    def metrics(self) -> dict:
        def side(p: Pipeline | None) -> dict:
            if p is None:
                return {}
            return {
                "direction": p.label,
                "summary": summarize(p.turns),
                "dropped_echo": sum(1 for t in p.turns if t.dropped == "echo"),
                "missed": sum(1 for t in p.turns if t.dropped == "missed"),
                "paused": sum(1 for t in p.turns if t.dropped == "paused"),
                "offline": sum(1 for t in p.turns if t.dropped == "offline"),
                "turns": [t.metrics() for t in p.turns],
            }

        gate = self.gate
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
            "echo_gate": {
                "mode": gate.mode if gate else self.cfg.echo_gate,
                "active_at_end": gate.active if gate else False,
                "echo_stretches": gate.echo_stretches if gate else 0,
                "judged": gate.judged[-50:] if gate else [],
            },
            "offline_periods": self.offline_periods,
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
        self._loop = asyncio.get_running_loop()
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
            [self.tap],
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
        if self.user_paused:  # paused before the call started
            self.outgoing.set_mode(PAUSED)
        tasks: list[asyncio.Task] = []
        try:
            if self.wired:
                await _in_com_thread(self._duck_call_apps)
            if cfg.switch_defaults:
                await self._switch_defaults()
            cable.start()
            phones.start()
            mic.start()
            await asyncio.to_thread(loopback.start)
            self._devices.append(loopback)
            self._emit("call", "started", folder=str(self.record.dir), wired=self.wired)
            self._emit("call", "status", status=self.status)
            tasks = [
                asyncio.create_task(self.outgoing.run(), name="outgoing"),
                asyncio.create_task(self.incoming.run(), name="incoming"),
                asyncio.create_task(self._watch(), name="watch"),
            ]
            if cfg.device_monitor:
                tasks.append(asyncio.create_task(self._monitor(), name="monitor"))
            stop_wait = asyncio.create_task(self._stop.wait())
            await asyncio.wait([stop_wait, tasks[0], tasks[1]], return_when=asyncio.FIRST_COMPLETED)
            stop_wait.cancel()
        finally:
            self._stop.set()
            for p in (self.outgoing, self.incoming):
                p.stop()
            if self._recovering is not None:
                self._recovering.cancel()
            if tasks:
                await asyncio.wait(tasks, timeout=5)
                for t in tasks:
                    t.cancel()
            self._close_devices()
            with contextlib.suppress(Exception):
                await _in_com_thread(self._restore_call_apps)
            if self._switched_defaults:
                from mozhi.audio.defaults import restore

                with contextlib.suppress(Exception):
                    await _in_com_thread(lambda: restore(self._switched_defaults))
                self._switched_defaults = []
            fatal = (self.outgoing.fatal or self.incoming.fatal) if self.outgoing else None
            if self.offline_periods and self.offline_periods[-1]["seconds"] is None:
                self.offline_periods[-1]["seconds"] = round(
                    time.perf_counter() - self._offline_since, 1
                )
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
