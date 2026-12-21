"""One translation direction: audio in -> VAD -> STT (-> Translate) -> TTS -> audio out.

Architecture.md §4. A turn's speech-to-text socket opens the moment VAD hears
speech start, and audio streams to it while the person talks, so little work
is left after the pause. Turns are recognised and translated in parallel but
always played in the order they were spoken.

Every turn records timestamps (perf_counter seconds) so the PRD's
"voice starts within 3 s" metric can be measured.

Phase 3 additions, used by the incoming direction:
- `caption_stt`: in translate mode Sarvam's final is English only, so a second,
  caption-only session transcribes the source language for captions and the
  transcript. The voice never waits for it.
- `max_backlog_s`: if speech waiting to be spoken passes this, the oldest
  waiting turn is skipped and marked "[missed speech]" instead of played late.
- `turn_filter`: may drop a turn before it is spoken (the echo text check).

Phase 4 additions (Architecture.md §5.2, §7):
- **Modes.** "translating" (normal), "paused" and "passthrough". Leaving
  "translating" drops every turn not yet spoken, stops any voice still playing
  and closes their STT sockets, so nothing said before or during a pause is
  ever played later. While paused the source is read and thrown away (no STT,
  no cost). In pass-through (Sarvam unreachable) the source audio goes straight
  to the sinks, so the call is never silent.
- `stalled()`: a turn that ended but has no STT final after 2 s. The session
  uses it, with retryable errors, to decide the service is offline.

Phase 5 additions (Architecture.md §6.1, §6.2, §6.4):
- `glossary`: terms swapped for placeholders around Translate (or, into
  English, spelled the glossary's way), and "say it as" spellings for the voice.
- Numbers said in words are written as digits before Translate
  (features.numbers.digits_for_translation): the live test showed Translate
  gets word numbers wrong and digits right.
- `speak_hook(turn, text)` may change what is spoken (the read-back question).
- `announce(text, kind)`: a line Mozhi itself says (the consent line, "please
  repeat the number"), played in turn order like any translation.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Protocol

import numpy as np

from mozhi.audio.resample import StreamResampler, float_to_pcm16, pcm16_to_float
from mozhi.engine.routing import Direction
from mozhi.engine.vad import SAMPLE_RATE, EventKind, SegmenterConfig, VoiceDetector
from mozhi.features.glossary import Glossary
from mozhi.features.numbers import digits_for_translation
from mozhi.sarvam.client import TTS_RATE, AuthError, CreditsError, SarvamClient, SarvamError

log = logging.getLogger(__name__)

POLL_S = 0.02
STOP_GRACE_S = 3.0  # on stop, how long to let the turn in progress finish speaking
CAPTION_WAIT_S = 3.0  # how long a finished turn waits for its caption text
MISSED_SPEECH = "[missed speech]"
STALL_S = 2.0  # no STT final this long after the end of speech: offline (Architecture.md §7)
CONNECT_STALL_S = 3.0  # STT socket still not open this long after speech started
PASSTHROUGH_MAX_LAG_S = 0.4  # pass-through drops queued audio beyond this, to stay live

TRANSLATING, PAUSED, PASSTHROUGH = "translating", "paused", "passthrough"
MODE_DROP_REASON = {PAUSED: "paused", PASSTHROUGH: "offline"}
ABORTED = set(MODE_DROP_REASON.values())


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

    def clear(self) -> None: ...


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
    wall_start: float = 0.0  # time.time() at speech start, for captions and the transcript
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
    dropped: str = ""  # why the turn was not spoken: echo, missed, paused, offline
    overlapped: bool = False  # heard while Mozhi's outgoing voice was playing (set by the session)
    tts_seconds: float = 0.0
    numbers: dict = field(default_factory=dict)  # features.numbers.analyze() (set by the session)
    flagged: bool = False  # the host marked it as a bad translation
    announcement: str = ""  # "consent" or "repeat": a line Mozhi says, not a translation
    glossary_note: str = ""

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
            "dropped": self.dropped,
            "overlapped": self.overlapped,
            "wall_start": round(self.wall_start, 3),
            "numbers": {k: v for k, v in self.numbers.items() if not k.startswith("_")},
            "flagged": self.flagged,
            "announcement": self.announcement,
            "glossary_note": self.glossary_note,
        }


@dataclass
class _ActiveTurn:
    turn: Turn
    audio: asyncio.Queue  # pcm16 bytes, None at the end
    text_ready: asyncio.Future
    task: asyncio.Task | None = None
    caption_task: asyncio.Task | None = None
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
        caption_stt: bool = False,
        max_backlog_s: float | None = None,
        turn_filter: Callable[[Turn], str | None] | None = None,
        glossary: Glossary | None = None,
        speak_hook: Callable[[Turn, str], str] | None = None,
    ):
        self.direction = direction
        self.client = client
        self.source = source
        self.sinks = sinks
        self.voice = voice
        self.translate_mode = translate_mode
        self.caption_stt = caption_stt and direction.stt_mode == "translate"
        self.max_backlog_s = max_backlog_s
        self.turn_filter = turn_filter
        self.glossary = glossary if glossary else None
        self.speak_hook = speak_hook
        self.catching_up = False
        self._on_event = on_event or (lambda kind, data: None)
        self._detector = VoiceDetector(segmenter)
        self._resampler = StreamResampler(source.samplerate, SAMPLE_RATE)
        self._play_queue: asyncio.Queue[_ActiveTurn | None] = asyncio.Queue()
        self._stop = asyncio.Event()
        self._counter = itertools.count(1)
        self._current: _ActiveTurn | None = None
        self._pending: deque[_ActiveTurn] = deque()  # started, not yet spoken or dropped
        self._recognisers: set[asyncio.Task] = set()
        self.turns: list[Turn] = []
        self.fatal: SarvamError | None = None
        self._mode = TRANSLATING
        self._pt_resampler: StreamResampler | None = None
        for sink in sinks:
            if sink.samplerate != TTS_RATE:
                raise ValueError(f"sinks must run at {TTS_RATE} Hz (TTS rate)")

    @property
    def label(self) -> str:
        return f"{self.direction.source}->{self.direction.target}"

    def stop(self) -> None:
        self._stop.set()

    def announce(self, text: str, kind: str) -> Turn | None:
        """Say `text` (already in the target language) after anything queued.

        Only while translating: never while paused or offline. Call from the
        event loop's thread.
        """
        if self._mode != TRANSLATING or not text or self._stop.is_set():
            return None
        turn = Turn(
            index=next(self._counter),
            direction=self.label,
            wall_start=time.time(),
            target_text=text,
            announcement=kind,
        )
        active = _ActiveTurn(turn, asyncio.Queue(), asyncio.get_running_loop().create_future())
        active.text_ready.set_result(text)
        self.turns.append(turn)
        self._pending.append(active)
        self._play_queue.put_nowait(active)
        self._emit("announce", turn=turn.index, text=text, kind=kind)
        return turn

    # ---- modes: translating, paused, pass-through ----

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Switch mode; call from the event loop's thread."""
        if mode not in (TRANSLATING, PAUSED, PASSTHROUGH):
            raise ValueError(mode)
        if mode == self._mode:
            return
        previous, self._mode = self._mode, mode
        if previous == TRANSLATING:
            self._abort_all(MODE_DROP_REASON[mode])
        # Start clean: no half-heard sentence carries across a mode change.
        self._detector.reset()
        self._resampler = StreamResampler(self.source.samplerate, SAMPLE_RATE)
        self._pt_resampler = (
            StreamResampler(self.source.samplerate, TTS_RATE) if mode == PASSTHROUGH else None
        )
        log.info("%s: %s -> %s", self.label, previous, mode)
        self._emit("mode", mode=mode, previous=previous)

    def _abort_all(self, reason: str) -> None:
        """Drop every turn not yet spoken, and silence what is playing now."""
        if self._current is not None:
            self._current.audio.put_nowait(None)
            self._current = None
        for active in list(self._pending):
            if not active.turn.dropped:
                active.turn.dropped = reason
            if not active.text_ready.done():
                active.text_ready.set_result("")
            for task in (active.task, active.caption_task):
                if task is not None and not task.done():
                    task.cancel()
        for sink in self.sinks:
            sink.clear()
        self._set_catching_up(False)

    def _pass_through(self, block: np.ndarray) -> None:
        assert self._pt_resampler is not None
        audio = self._pt_resampler.process(block)
        if not audio.size:
            return
        for sink in self.sinks:
            if sink.queued_seconds() > PASSTHROUGH_MAX_LAG_S:
                sink.clear()  # stay live rather than drift behind
            sink.enqueue(audio)

    def stalled(self, now: float | None = None) -> str:
        """Why the service looks stuck ("" if it doesn't): Architecture.md §7."""
        if self._mode != TRANSLATING:
            return ""
        now = now or time.perf_counter()
        for active in self._pending:
            t = active.turn
            if t.error or t.dropped or active.text_ready.done():
                continue
            if t.t_vad_end and not t.t_stt_final and now - t.t_vad_end > STALL_S:
                return f"no transcript {now - t.t_vad_end:.1f} s after turn {t.index} ended"
            if not t.t_stt_connected and now - t.t_speech_start > CONNECT_STALL_S:
                return f"speech-to-text not connected after {now - t.t_speech_start:.1f} s"
        return ""

    def _emit(self, kind: str, /, **data) -> None:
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
                    if self._mode == TRANSLATING:
                        self._handle_audio(block)
                    elif self._mode == PASSTHROUGH:
                        self._pass_through(block)
                    # PAUSED: read and thrown away (no STT, nothing sent)
                await asyncio.sleep(POLL_S)
        finally:
            # Let the turn in progress finish, but never hang on the way out.
            if self._current is not None:
                self._end_turn("stopped", 0.0)
            self._play_queue.put_nowait(None)
            await asyncio.wait({player}, timeout=STOP_GRACE_S)
            tasks = [player, *self._recognisers]
            tasks += [a.caption_task for a in self._pending if a.caption_task]
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def drain(self, timeout: float = 30.0) -> None:
        """Wait until every turn so far has been played (for offline tests)."""
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            if self._current is None and not self._pending:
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
        turn = Turn(
            index=next(self._counter),
            direction=self.label,
            wall_start=time.time(),
            t_speech_start=now,
        )
        turn.speech_seconds = len(preroll) / SAMPLE_RATE
        active = _ActiveTurn(turn, asyncio.Queue(), asyncio.get_running_loop().create_future())
        active.audio.put_nowait(float_to_pcm16(preroll))
        active.task = asyncio.create_task(self._recognise(active))
        self._recognisers.add(active.task)
        active.task.add_done_callback(self._recognisers.discard)
        self._current = active
        self.turns.append(turn)
        self._pending.append(active)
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
        caption = self.client.stt_session(d.source, "transcribe") if self.caption_stt else None
        try:
            if caption is not None:
                opened = await asyncio.gather(
                    session.open(), caption.open(), return_exceptions=True
                )
                if isinstance(opened[0], BaseException):
                    raise opened[0]
                if isinstance(opened[1], BaseException):
                    log.warning("caption STT unavailable for turn %d: %s", turn.index, opened[1])
                    caption = None
            else:
                await session.open()
            turn.t_stt_connected = time.perf_counter()
            await session.speech_start()
            if caption is not None:
                caption = await self._safe_caption(caption, caption.speech_start())
            while (pcm := await active.audio.get()) is not None:
                await session.send_audio(pcm)
                if caption is not None:
                    caption = await self._safe_caption(caption, caption.send_audio(pcm))
            if caption is not None:
                # Runs alongside; the voice never waits for the caption text.
                active.caption_task = asyncio.create_task(self._caption_final(active, caption))
                caption = None
            final = (await session.finish()).strip()
            turn.t_stt_final = time.perf_counter()
            if d.stt_mode == "translate":
                # The final is already English; the source-language words come from the
                # partials until the caption session (if any) gives the full sentence.
                if not turn.source_text:
                    turn.source_text = session.last_partial or ""
                turn.target_text = self.glossary.canonical(final) if self.glossary else final
                turn.t_translated = turn.t_stt_final
            else:
                turn.source_text = final
                if final:
                    turn.target_text = await self._translate(turn, final)
                turn.t_translated = time.perf_counter()
            self._emit("text", turn=turn.index, source=turn.source_text, target=turn.target_text)
            active.text_ready.set_result(turn.target_text)
        except SarvamError as exc:
            self._fail(active, exc)
        except Exception as exc:  # noqa: BLE001 - one bad turn must not end the call
            log.exception("turn %d failed", turn.index)
            self._fail(active, SarvamError(repr(exc), retryable=_is_network_error(exc)))
        finally:
            # Drain audio that arrived after a failure so the queue doesn't grow.
            while not active.audio.empty():
                active.audio.get_nowait()
            await session.close()
            if caption is not None:
                await caption.close()

    async def _translate(self, turn: Turn, text: str) -> str:
        """Translate with the glossary kept exact and spoken numbers written as digits.

        From English, terms go through as placeholders ("XQ1"), which Sarvam keeps
        and translates well around. From Tamil or Hindi, placeholders made the
        sentence worse (live test, 21 Dec 2026) while a plain translation already
        kept the names, so there the plain one goes first and placeholders are
        only the fallback when a term didn't come through.
        """
        d = self.direction
        plain = digits_for_translation(text, d.source)
        terms = self.glossary.terms_in(text) if self.glossary else []
        if not terms:
            return await self.client.translate(plain, d.source, d.target, mode=self.translate_mode)
        first: tuple[str, list[str]] | None = None
        if d.source != "en":
            out = self.glossary.canonical(
                await self.client.translate(plain, d.source, d.target, mode=self.translate_mode)
            )
            first = (out, self.glossary.contains_all(out, terms))
            if not first[1]:
                return out
            log.info("turn %d: glossary term changed; translating with placeholders", turn.index)
        sent, mapping = self.glossary.protect(text)
        sent = digits_for_translation(sent, d.source)
        out = await self.client.translate(sent, d.source, d.target, mode=self.translate_mode)
        out, missing = self.glossary.restore(out, mapping)
        if not missing:
            return out
        # The translator lost a placeholder (CON-09).
        log.info("turn %d: glossary placeholder lost (%s)", turn.index, missing)
        if first is None:  # from English: once more without them
            out = self.glossary.canonical(
                await self.client.translate(plain, d.source, d.target, mode=self.translate_mode)
            )
            still = self.glossary.contains_all(out, terms)
        else:  # keep whichever try lost fewer terms
            still = missing
            if len(first[1]) < len(missing):
                out, still = first
        if still:
            turn.glossary_note = f"glossary: {', '.join(still)} may have been translated"
        return out

    async def _safe_caption(self, caption, op):
        """Run one caption-session step; on failure drop the caption session, not the turn."""
        try:
            await op
            return caption
        except Exception as exc:  # noqa: BLE001
            log.warning("caption STT failed: %s", exc)
            await caption.close()
            return None

    async def _caption_final(self, active: _ActiveTurn, caption) -> None:
        turn = active.turn
        try:
            text = (await caption.finish()).strip()
            if text:
                turn.source_text = text
                self._emit("source_text", turn=turn.index, source=text)
        except Exception as exc:  # noqa: BLE001 - captions are best effort
            log.warning("caption STT final failed for turn %d: %s", turn.index, exc)
        finally:
            await caption.close()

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
        self._emit(
            "turn_failed", turn=active.turn.index, error=str(exc), retryable=bool(exc.retryable)
        )

    # ---- speak, strictly in turn order ----

    def _backlog_seconds(self) -> float:
        """Speech waiting to be spoken: pending turns plus audio still queued to play."""
        return sum(a.turn.speech_seconds for a in self._pending) + self.sinks[0].queued_seconds()

    def _too_far_behind(self) -> bool:
        """Over the cap, counting audio still queued to play and all speech waiting.

        A lone turn with nothing queued ahead of it is never skipped, however long.
        """
        if self.max_backlog_s is None:
            return False
        if self.sinks[0].queued_seconds() <= 0 and len(self._pending) <= 1:
            return False
        return self._backlog_seconds() > self.max_backlog_s

    def _set_catching_up(self, value: bool) -> None:
        if value != self.catching_up:
            self.catching_up = value
            self._emit("catching_up", active=value)

    async def _player(self) -> None:
        while (active := await self._play_queue.get()) is not None:
            turn = active.turn
            text = await active.text_ready
            if not turn.dropped and self._too_far_behind():
                # Skip the oldest turn rather than play it very late.
                # Its words still reach the captions and transcript.
                turn.dropped = "missed"
                self._emit("missed", turn=turn.index)
            self._set_catching_up(len(self._pending) > 1)
            if text and not turn.dropped and self.turn_filter is not None:
                reason = self.turn_filter(turn)
                if reason:
                    turn.dropped = reason
                    self._emit("dropped", turn=turn.index, reason=reason, text=text)
            try:
                if text and not turn.dropped:
                    await self._speak(turn, text)
            except SarvamError as exc:
                self._fail(active, exc)
            finally:
                if active.caption_task is not None and turn.dropped not in ABORTED:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(asyncio.shield(active.caption_task), CAPTION_WAIT_S)
                if self._pending and self._pending[0] is active:
                    self._pending.popleft()
                elif active in self._pending:
                    self._pending.remove(active)
                self._set_catching_up(len(self._pending) > 1)
            self._emit("turn_done", **turn.metrics())
            log.info("turn %s", turn.metrics())

    def _speech_text(self, turn: Turn, text: str) -> str:
        if self.speak_hook is not None and not turn.announcement:
            try:
                text = self.speak_hook(turn, text) or text
            except Exception:  # noqa: BLE001 - a read-back problem must not lose the turn
                log.exception("speak hook failed")
        if self.glossary:
            text = self.glossary.for_speech(text)
        return text

    async def _speak(self, turn: Turn, text: str) -> None:
        first = True
        backlog = 0.0
        speech = self._speech_text(turn, text)
        async for pcm in self.client.tts_stream(
            speech, self.direction.target, self.voice, TTS_RATE
        ):
            if turn.dropped:  # paused or offline while this turn was being spoken
                return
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


def _is_network_error(exc: BaseException) -> bool:
    if isinstance(exc, OSError | TimeoutError):
        return True
    return type(exc).__module__.split(".")[0] in ("websockets", "httpx", "httpcore")


def summarize(turns: list[Turn]) -> dict:
    """Median and 90th-percentile delays, and how many turns met the 3 s target."""
    turns = [t for t in turns if not t.announcement]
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
