"""One translation direction: audio in -> VAD -> STT (-> Translate) -> TTS -> audio out.

Architecture.md §4. A turn's speech-to-text socket opens the moment VAD hears
speech start, and audio streams to it while the person talks, so little work
is left after the pause. Turns are recognised and translated in parallel but
always played in the order they were spoken.

Every turn records timestamps (perf_counter seconds) so the PRD's
"voice starts within 3 s" metric can be measured.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Protocol

import numpy as np

from mozhi.audio.resample import StreamResampler, float_to_pcm16, pcm16_to_float
from mozhi.engine.routing import Direction
from mozhi.engine.vad import SAMPLE_RATE, EventKind, SegmenterConfig, VoiceDetector
from mozhi.sarvam.client import TTS_RATE, AuthError, CreditsError, SarvamClient, SarvamError

log = logging.getLogger(__name__)

POLL_S = 0.02
STOP_GRACE_S = 3.0  # on stop, how long to let the turn in progress finish speaking


class AudioSource(Protocol):
    samplerate: int

    def read(self) -> np.ndarray:
        """Return whatever audio arrived since the last call (mono float32)."""
        ...


class AudioSink(Protocol):
    samplerate: int
    play_start_time: float

    def enqueue(self, audio: np.ndarray) -> None: ...

    def queued_seconds(self) -> float: ...


class RingSource:
    """Adapts MicCapture (or anything with .ring and .samplerate) to AudioSource."""

    def __init__(self, capture):
        self.capture = capture
        self.samplerate = capture.samplerate

    def read(self) -> np.ndarray:
        return self.capture.ring.read()


@dataclass
class Turn:
    index: int
    direction: str
    t_speech_start: float = 0.0  # VAD confirmed speech
    t_last_voice: float = 0.0  # last voiced audio (VAD end minus the quiet it waited for)
    t_vad_end: float = 0.0
    t_stt_connected: float = 0.0
    t_stt_final: float = 0.0
    t_translated: float = 0.0
    t_tts_first_byte: float = 0.0
    t_enqueued: float = 0.0
    t_play_start: float = 0.0
    end_reason: str = ""
    speech_seconds: float = 0.0
    source_text: str = ""
    target_text: str = ""
    error: str = ""
    tts_seconds: float = 0.0

    def ms(self, a: str, b: str) -> int | None:
        ta, tb = getattr(self, a), getattr(self, b)
        return round((tb - ta) * 1000) if ta and tb else None

    def metrics(self) -> dict:
        """Durations in ms; delay_ms is end of speech to voice start (the PRD metric)."""
        return {
            "turn": self.index,
            "direction": self.direction,
            "end_reason": self.end_reason,
            "speech_s": round(self.speech_seconds, 2),
            "vad_wait_ms": self.ms("t_last_voice", "t_vad_end"),
            "stt_ms": self.ms("t_vad_end", "t_stt_final"),
            "translate_ms": self.ms("t_stt_final", "t_translated"),
            "tts_first_byte_ms": self.ms("t_translated", "t_tts_first_byte"),
            "to_playback_ms": self.ms("t_tts_first_byte", "t_play_start"),
            "delay_ms": self.ms("t_last_voice", "t_play_start"),
            "source_text": self.source_text,
            "target_text": self.target_text,
            "tts_s": round(self.tts_seconds, 2),
            "error": self.error,
        }


@dataclass
class _ActiveTurn:
    turn: Turn
    audio: asyncio.Queue  # pcm16 bytes, None at the end
    text_ready: asyncio.Future
    task: asyncio.Task | None = None
    partials: list[str] = field(default_factory=list)


class Pipeline:
    """Runs one direction until stop() is called (or a fatal key/credit error)."""

    def __init__(
        self,
        direction: Direction,
        client: SarvamClient,
        source: AudioSource,
        sinks: list[AudioSink],
        voice: str | None = None,
        on_event: Callable[[str, dict], None] | None = None,
        segmenter: SegmenterConfig | None = None,
        translate_mode: str = "modern-colloquial",
    ):
        self.direction = direction
        self.client = client
        self.source = source
        self.sinks = sinks
        self.voice = voice
        self.translate_mode = translate_mode
        self._on_event = on_event or (lambda kind, data: None)
        self._detector = VoiceDetector(segmenter)
        self._resampler = StreamResampler(source.samplerate, SAMPLE_RATE)
        self._play_queue: asyncio.Queue[_ActiveTurn | None] = asyncio.Queue()
        self._stop = asyncio.Event()
        self._counter = itertools.count(1)
        self._current: _ActiveTurn | None = None
        self._unplayed = 0  # turns started but not yet spoken (or dropped)
        self._recognisers: set[asyncio.Task] = set()
        self.turns: list[Turn] = []
        self.fatal: SarvamError | None = None
        for sink in sinks:
            if sink.samplerate != TTS_RATE:
                raise ValueError(f"sinks must run at {TTS_RATE} Hz (TTS rate)")

    @property
    def label(self) -> str:
        return f"{self.direction.source}->{self.direction.target}"

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, kind: str, **data) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 - a UI callback must never break the pipeline
            log.exception("event callback failed")

    async def run(self) -> None:
        player = asyncio.create_task(self._player())
        try:
            while not self._stop.is_set():
                block = self.source.read()
                if block.size:
                    self._handle_audio(block)
                await asyncio.sleep(POLL_S)
        finally:
            # Let the turn in progress finish, but never hang on the way out.
            if self._current is not None:
                self._end_turn("stopped", 0.0)
            self._play_queue.put_nowait(None)
            await asyncio.wait({player}, timeout=STOP_GRACE_S)
            for task in (player, *self._recognisers):
                task.cancel()
            for task in (player, *self._recognisers):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def drain(self, timeout: float = 30.0) -> None:
        """Wait until every turn so far has been played (for offline tests)."""
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            if self._current is None and self._unplayed == 0:
                return
            await asyncio.sleep(0.05)

    # ---- capture side ----

    def _handle_audio(self, block: np.ndarray) -> None:
        audio16k = self._resampler.process(block)
        now = time.perf_counter()
        for event in self._detector.process(audio16k):
            if event.kind is EventKind.START:
                self._start_turn(event.audio, now)
            elif event.kind is EventKind.AUDIO and self._current is not None:
                self._current.audio.put_nowait(float_to_pcm16(event.audio))
                self._current.turn.speech_seconds += len(event.audio) / SAMPLE_RATE
            elif event.kind is EventKind.END and self._current is not None:
                self._end_turn(event.reason, event.trailing_silence_s, now)

    def _start_turn(self, preroll: np.ndarray, now: float) -> None:
        turn = Turn(index=next(self._counter), direction=self.label, t_speech_start=now)
        turn.speech_seconds = len(preroll) / SAMPLE_RATE
        active = _ActiveTurn(turn, asyncio.Queue(), asyncio.get_running_loop().create_future())
        active.audio.put_nowait(float_to_pcm16(preroll))
        active.task = asyncio.create_task(self._recognise(active))
        self._recognisers.add(active.task)
        active.task.add_done_callback(self._recognisers.discard)
        self._current = active
        self.turns.append(turn)
        self._unplayed += 1
        self._play_queue.put_nowait(active)
        self._emit("speech_start", turn=turn.index)

    def _end_turn(self, reason: str, trailing_silence_s: float, now: float | None = None) -> None:
        active, self._current = self._current, None
        if active is None:
            return
        now = now or time.perf_counter()
        active.turn.t_vad_end = now
        active.turn.t_last_voice = now - trailing_silence_s
        active.turn.end_reason = reason
        active.audio.put_nowait(None)
        self._emit("speech_end", turn=active.turn.index, reason=reason)

    # ---- recognise and translate (one task per turn, in parallel) ----

    async def _recognise(self, active: _ActiveTurn) -> None:
        turn, d = active.turn, self.direction

        def on_partial(text: str) -> None:
            active.partials.append(text)
            self._emit("partial", turn=turn.index, text=text)

        session = self.client.stt_session(d.source, d.stt_mode, on_partial)
        try:
            await session.open()
            turn.t_stt_connected = time.perf_counter()
            await session.speech_start()
            while (pcm := await active.audio.get()) is not None:
                await session.send_audio(pcm)
            final = (await session.finish()).strip()
            turn.t_stt_final = time.perf_counter()
            if d.stt_mode == "translate":
                # The final is already English; the source-language words come from the partials.
                turn.source_text = session.last_partial or ""
                turn.target_text = final
                turn.t_translated = turn.t_stt_final
            else:
                turn.source_text = final
                if final:
                    turn.target_text = await self.client.translate(
                        final, d.source, d.target, mode=self.translate_mode
                    )
                turn.t_translated = time.perf_counter()
            self._emit("text", turn=turn.index, source=turn.source_text, target=turn.target_text)
            active.text_ready.set_result(turn.target_text)
        except SarvamError as exc:
            self._fail(active, exc)
        except Exception as exc:  # noqa: BLE001 - one bad turn must not end the call
            log.exception("turn %d failed", turn.index)
            self._fail(active, SarvamError(repr(exc)))
        finally:
            # Drain audio that arrived after a failure so the queue doesn't grow.
            while not active.audio.empty():
                active.audio.get_nowait()
            await session.close()

    def _fail(self, active: _ActiveTurn, exc: SarvamError) -> None:
        # Release the turn first, so nothing below can leave the player waiting on it.
        if not active.text_ready.done():
            active.text_ready.set_result("")
        active.turn.error = str(exc)
        log.warning("turn %d (%s) failed: %s", active.turn.index, self.label, exc)
        if isinstance(exc, AuthError | CreditsError):
            self.fatal = exc
            self.stop()
            self._emit("fatal", error=str(exc), error_type=type(exc).__name__)
        self._emit("turn_failed", turn=active.turn.index, error=str(exc))

    # ---- speak, strictly in turn order ----

    async def _player(self) -> None:
        while (active := await self._play_queue.get()) is not None:
            text = await active.text_ready
            turn = active.turn
            try:
                if text:
                    await self._speak(turn, text)
            except SarvamError as exc:
                self._fail(active, exc)
            finally:
                self._unplayed -= 1
            self._emit("turn_done", **turn.metrics())
            log.info("turn %s", turn.metrics())

    async def _speak(self, turn: Turn, text: str) -> None:
        first = True
        backlog = 0.0
        async for pcm in self.client.tts_stream(text, self.direction.target, self.voice, TTS_RATE):
            audio = pcm16_to_float(pcm)
            if first:
                turn.t_tts_first_byte = time.perf_counter()
                backlog = self.sinks[0].queued_seconds()
            for sink in self.sinks:
                sink.enqueue(audio)
            if first:
                turn.t_enqueued = time.perf_counter()
                self._emit("voice_start", turn=turn.index)
                first = False
            turn.tts_seconds += len(audio) / TTS_RATE
        if not turn.t_enqueued:
            return
        if backlog > 0.05:
            # Still playing the turn before: this one starts when that audio runs out.
            turn.t_play_start = turn.t_enqueued + backlog
            return
        # The sink notes when it goes from silence to sound; give it a moment to start.
        sink = self.sinks[0]
        for _ in range(25):
            if sink.play_start_time >= turn.t_enqueued - 0.05:
                break
            await asyncio.sleep(0.02)
        started = sink.play_start_time
        turn.t_play_start = started if started >= turn.t_enqueued - 0.05 else turn.t_enqueued


def summarize(turns: list[Turn]) -> dict:
    """Median and 90th-percentile delays, and how many turns met the 3 s target."""
    delays = [m["delay_ms"] for t in turns if (m := t.metrics())["delay_ms"] is not None]
    if not delays:
        return {"turns": len(turns), "voiced_turns": 0}
    arr = np.array(delays)
    return {
        "turns": len(turns),
        "voiced_turns": len(delays),
        "delay_median_ms": int(np.median(arr)),
        "delay_p90_ms": int(np.percentile(arr, 90)),
        "within_3s": int((arr <= 3000).sum()),
        "failed": sum(1 for t in turns if t.error),
    }


def turn_record(turn: Turn) -> dict:
    """Everything about a turn, for the debug log (texts included; no audio)."""
    return {**turn.metrics(), "raw": asdict(turn)}
