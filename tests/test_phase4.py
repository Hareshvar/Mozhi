"""Phase 4: pause, pass-through, stall detection, echo-aware gate, offline, call-app checks."""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest
import scipy.signal as sig
from test_phase2 import FakeClient, FakeSession, FakeSource, ProbVad

from mozhi.audio.sessions import CallAppAudio, call_app_problems
from mozhi.engine import gating, routing
from mozhi.engine import pipeline as pl
from mozhi.engine.gating import (
    GATE_ALWAYS,
    GATE_AUTO,
    GATE_NEVER,
    EchoAwareGate,
    EchoGate,
    EchoTextFilter,
    Envelope,
    GatedSource,
    OutgoingTap,
)
from mozhi.engine.pipeline import PASSTHROUGH, PAUSED, TRANSLATING, Pipeline

SR = 16000


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class RecSink:
    """Records everything enqueued; clear() empties the queue."""

    samplerate = 24000

    def __init__(self):
        self.audio: list[np.ndarray] = []
        self.cleared = 0
        self.play_start_time = 0.0
        self.last_sound_time = 0.0
        self._queued = 0.0

    def enqueue(self, audio):
        if not self.audio:
            self.play_start_time = time.perf_counter()
        self.audio.append(np.asarray(audio))

    def queued_seconds(self):
        return self._queued

    def clear(self):
        self.cleared += 1
        self._queued = 0.0

    @property
    def seconds(self):
        return sum(len(a) for a in self.audio) / self.samplerate


async def start(p: Pipeline):
    p._detector.vad = ProbVad()
    return asyncio.create_task(p.run())


async def finish(p: Pipeline, task, source):
    while source.pos < len(source.audio):
        await asyncio.sleep(0.02)
    await p.drain(5)
    p.stop()
    await task


# ---- pause ----


def test_pause_drops_turn_in_flight_and_ignores_speech_while_paused():
    async def go():
        client = FakeClient([1.0] * 10)  # slow STT: the turn is still in flight when paused
        # turn 1, then (paused) turn 2, then (resumed) turn 3; 4x real time
        source = FakeSource(
            [(0.2, False), (1.0, True), (1.6, False), (1.0, True), (1.6, False), (1.0, True)]
            + [(2.0, False)]
        )
        sink = RecSink()
        events = []
        p = Pipeline(
            routing.Direction("en", "ta"),
            client,
            source,
            [sink],
            on_event=lambda k, d: events.append((k, d)),
        )
        task = await start(p)
        # turn 1 ends at about 2.9 s of audio (0.72 s real time); pause just after
        while not any(k == "speech_end" for k, _ in events):
            await asyncio.sleep(0.01)
        p.set_mode(PAUSED)
        # stay paused through turn 2 (audio 2.9-5.5 s = real 0.72-1.4 s)
        while source.pos < int(5.6 * SR):
            await asyncio.sleep(0.01)
        p.set_mode(TRANSLATING)
        await finish(p, task, source)
        return p, client, sink, events

    p, client, sink, events = asyncio.run(go())
    assert p.turns[0].dropped == "paused"
    assert len(p.turns) == 2  # the speech during the pause never became a turn
    assert p.turns[1].dropped == "" and p.turns[1].target_text
    assert len(client.spoken) == 1  # only the turn after resume was spoken
    assert sink.cleared >= 1
    modes = [d["mode"] for k, d in events if k == "mode"]
    assert modes == [PAUSED, TRANSLATING]


def test_pause_stops_voice_already_playing():
    class SlowTtsClient(FakeClient):
        async def tts_stream(self, text, lang, speaker=None, sample_rate=24000):
            self.spoken.append(text)
            for _ in range(20):
                await asyncio.sleep(0.05)
                yield pl.float_to_pcm16(np.full(2400, 0.1, np.float32))

    async def go():
        client = SlowTtsClient([0.0] * 5)
        source = FakeSource([(0.2, False), (1.0, True), (4.0, False)])
        sink = RecSink()
        events = []
        p = Pipeline(
            routing.Direction("en", "ta"),
            client,
            source,
            [sink],
            on_event=lambda k, d: events.append((k, d)),
        )
        task = await start(p)
        while not any(k == "voice_start" for k, _ in events):
            await asyncio.sleep(0.01)
        p.set_mode(PAUSED)
        chunks = len(sink.audio)
        await asyncio.sleep(0.3)
        assert len(sink.audio) == chunks  # nothing more was sent
        await finish(p, task, source)
        return p

    p = asyncio.run(go())
    assert p.turns[0].dropped == "paused"


# ---- pass-through ----


def test_passthrough_forwards_source_audio_without_sarvam():
    async def go():
        client = FakeClient([])  # any STT call would fail: no delays left
        source = FakeSource([(0.5, True), (0.5, False)])
        sink = RecSink()
        p = Pipeline(routing.Direction("en", "ta"), client, source, [sink])
        p.set_mode(PASSTHROUGH)
        task = await start(p)
        await finish(p, task, source)
        return p, client, sink

    p, client, sink = asyncio.run(go())
    assert p.turns == [] and client.spoken == []
    assert sink.seconds == pytest.approx(1.0, abs=0.05)  # 16 kHz in, 24 kHz out, same length
    loud = np.concatenate(sink.audio)[: int(0.45 * 24000)]
    assert np.abs(loud).mean() > 0.05


def test_passthrough_stays_live_by_dropping_old_audio():
    sink = RecSink()
    p = Pipeline(routing.Direction("en", "ta"), FakeClient([]), FakeSource([(0.1, False)]), [sink])
    p.set_mode(PASSTHROUGH)
    sink._queued = 1.0  # far behind
    p._pass_through(np.zeros(1600, np.float32))
    assert sink.cleared == 2  # once on entering pass-through, once for the lag


def test_set_mode_rejects_unknown():
    p = Pipeline(routing.Direction("en", "ta"), FakeClient([]), FakeSource([(0.1, False)]), [])
    with pytest.raises(ValueError):
        p.set_mode("sleep")


# ---- stall detection and failures ----


def test_stalled_when_no_final_after_two_seconds():
    async def go():
        client = FakeClient([30.0])  # the final never comes
        source = FakeSource([(0.2, False), (1.0, True), (1.0, False)])
        p = Pipeline(routing.Direction("en", "ta"), client, source, [RecSink()])
        task = await start(p)
        while source.pos < len(source.audio):
            await asyncio.sleep(0.02)
        turn = p.turns[0]
        assert turn.t_vad_end
        assert p.stalled(turn.t_vad_end + 1.0) == ""
        reason = p.stalled(turn.t_vad_end + 2.5)
        p.stop()
        await task
        return reason

    assert "no transcript" in asyncio.run(go())


def test_network_errors_are_retryable():
    assert pl._is_network_error(ConnectionResetError())
    assert pl._is_network_error(TimeoutError())
    assert not pl._is_network_error(ValueError("bad"))


def test_retryable_failure_is_reported():
    class DownClient(FakeClient):
        def stt_session(self, lang, mode, on_partial=None):
            s = FakeSession(lang, mode, on_partial, 0.0)

            async def refuse():
                raise pl.SarvamError("STT connect failed", retryable=True)

            s.open = refuse
            return s

    async def go():
        source = FakeSource([(0.2, False), (1.0, True), (1.0, False)])
        events = []
        p = Pipeline(
            routing.Direction("en", "ta"),
            DownClient([]),
            source,
            [RecSink()],
            on_event=lambda k, d: events.append((k, d)),
        )
        task = await start(p)
        await finish(p, task, source)
        return events

    failed = [d for k, d in asyncio.run(go()) if k == "turn_failed"]
    assert failed and failed[0]["retryable"] is True


# ---- echo-aware gate ----


def speech(seconds, seed):
    """Syllable-like bursts of noise with short and long pauses."""
    r = np.random.default_rng(seed)
    n = int(seconds * SR)
    env = np.zeros(n)
    t = 0
    while t < n:
        syl = int(r.uniform(0.1, 0.3) * SR)
        piece = np.hanning(syl) * r.uniform(0.3, 1)
        env[t : t + syl] = piece[: len(env[t : t + syl])]
        t += syl + int(r.choice([0.03, 0.05, 0.4], p=[0.5, 0.35, 0.15]) * SR)
    return (r.standard_normal(n) * env * 0.2).astype(np.float32)


class TapSink:
    samplerate = SR
    last_sound_time = 0.0

    def queued_seconds(self):
        return 0.0

    def enqueue(self, audio):
        pass

    def clear(self):
        pass


BAND = sig.butter(2, [300 / (SR / 2), 3400 / (SR / 2)], "band")


def judge(outgoing, incoming, mode=GATE_AUTO):
    """Outgoing plays from t=0; incoming capture also starts at t=0."""
    tap = OutgoingTap(TapSink(), clock=lambda: 0.0)
    tap.enqueue(outgoing)
    env = Envelope()
    env.add(0.0, incoming, SR)
    changes = []
    gate = EchoAwareGate(
        EchoGate(tap), tap, env, mode=mode, on_change=lambda a, s: changes.append(a)
    )
    results = gate.poll(now=100.0)
    return gate, results, changes


def echo_of(out, delay_s, total_s=6.0, gain=0.15):
    d = int(delay_s * SR)
    echo = np.zeros(int(total_s * SR), np.float32)
    echo[d : d + len(out)] = sig.lfilter(*BAND, out) * gain
    return echo


@pytest.mark.parametrize("delay", [0.3, 0.8, 1.3])
def test_echo_detected_at_network_delays(delay):
    out = speech(4, 1)
    noise = np.random.default_rng(9).standard_normal(6 * SR).astype(np.float32) * 0.002
    gate, results, changes = judge(out, echo_of(out, delay) + noise)
    assert results[0]["score"] > 0.8
    assert results[0]["delay_s"] == pytest.approx(delay, abs=0.06)
    assert gate.active and changes == [True]


@pytest.mark.parametrize("seed", range(5))
def test_no_echo_for_independent_speech_or_silence(seed):
    out = speech(4, seed)
    far = speech(6, 100 + seed)
    noise = np.random.default_rng(seed).standard_normal(6 * SR).astype(np.float32) * 0.002
    for incoming in (far + noise, noise):
        gate, results, _ = judge(out, incoming)
        assert results[0]["score"] < gating.ECHO_CORRELATION
        assert not gate.active


def test_gate_clears_after_clean_stretches():
    clock = Clock(0.0)
    tap = OutgoingTap(TapSink(), clock=clock)
    env = Envelope()
    gate = EchoAwareGate(EchoGate(tap), tap, env)
    out = speech(3, 2)
    # stretch 1 at t=0 with echo
    tap.enqueue(out)
    env.add(0.0, echo_of(out, 0.5, total_s=5), SR)
    gate.poll(now=10)
    assert gate.active
    # three clean stretches (nothing comes back)
    for k in range(1, 4):
        clock.t = 10.0 * k
        tap.enqueue(speech(3, 10 + k))
        env.add(clock.t, np.zeros(5 * SR, np.float32), SR)
        gate.poll(now=clock.t + 8)
        assert gate.active == (k < gating.ECHO_CLEAN_STRETCHES)
    assert len(gate.judged) == 4


def test_gate_modes_always_and_never():
    out = speech(3, 3)
    gate, _, _ = judge(out, echo_of(out, 0.5), mode=GATE_NEVER)
    assert not gate.active
    gate, _, _ = judge(out, np.zeros(6 * SR, np.float32), mode=GATE_ALWAYS)
    assert gate.active  # always on, whatever comes back


def test_gate_only_closes_when_active_and_enabled():
    class Out:
        last_sound_time = 0.0

        def queued_seconds(self):
            return 1.0  # outgoing voice is playing

    base = EchoGate(Out())
    tap = OutgoingTap(TapSink())
    gate = EchoAwareGate(base, tap, Envelope())
    assert not gate.closed()  # default: no gate
    gate.active = True
    assert gate.closed()
    gate.enabled = False  # pass-through
    assert not gate.closed()


def test_short_stretches_are_not_judged():
    gate, results, _ = judge(speech(0.6, 4), np.zeros(3 * SR, np.float32))
    assert results == [] and gate.judged == []


def test_gated_source_records_envelope_even_when_gated():
    class Src:
        samplerate = 48000

        def __init__(self):
            self.blocks = [np.full((480, 2), 0.3, np.float32)] * 10  # ten 10 ms stereo blocks

        def read(self):
            return self.blocks.pop(0) if self.blocks else np.zeros((0, 2), np.float32)

    class Closed:
        def closed(self):
            return True

    clock = Clock(10.0)
    env = Envelope()
    src = GatedSource(Src(), Closed(), envelope=env, clock=clock)
    for _ in range(10):
        clock.t += 0.01
        block = src.read()
        assert not block.any()  # silenced
    values = env.window(gating.frame_of(10.0), gating.frame_of(10.1))
    assert len(values) == 5 and (values > -15).all()  # 0.3 rms is about -10 dB


def test_tap_tracks_play_times_and_overlap():
    clock = Clock(50.0)

    class Sink(TapSink):
        samplerate = 24000

        def __init__(self):
            self.queued = 0.0

        def queued_seconds(self):
            return self.queued

    sink = Sink()
    tap = OutgoingTap(sink, clock=clock)
    tap.enqueue(np.zeros(24000, np.float32))  # plays 50.0-51.0
    sink.queued = 1.0
    tap.enqueue(np.zeros(12000, np.float32))  # queued behind: 51.0-51.5, same stretch
    assert tap.stretches == [[50.0, 51.5]]
    assert tap.overlaps(52.5, 53.0)  # echo can still arrive up to 1.5 s later
    assert not tap.overlaps(53.1, 54.0)
    assert not tap.overlaps(48.0, 49.9)
    clock.t = 50.5
    tap.clear()  # pause: what hasn't played never will
    assert tap.stretches == [[50.0, 50.5]]


def test_text_check_is_stricter_for_overlapping_turns():
    f = EchoTextFilter()
    f.remember("Can you send the truck at ten tomorrow morning please")
    reply = "Can you send the truck tomorrow at ten"  # similar, not verbatim
    score = f.match(reply)
    assert 0.6 <= score < 0.8
    assert not f.is_echo(reply)  # a real reply after playback is kept
    assert f.is_echo(reply, overlapped=True)  # heard over Mozhi's voice: likely echo


# ---- session: modes, offline and recovery, warnings ----


class StubPipeline:
    def __init__(self, label):
        self.label = label
        self.mode = TRANSLATING
        self._pending = []
        self.sinks = []
        self.turns = []
        self.fatal = None

    def set_mode(self, mode):
        self.mode = mode

    def stalled(self, now=None):
        return ""


def make_session(**cfg):
    from mozhi.engine.session import CallConfig, CallSession

    s = CallSession(CallConfig(**cfg), FakeClient([]))
    s.outgoing, s.incoming = StubPipeline("en->ta"), StubPipeline("ta->en")
    s.gate = EchoAwareGate(EchoGate(TapSink()), OutgoingTap(TapSink()), Envelope())
    return s


def test_session_pause_only_pauses_outgoing():
    s = make_session()
    events = []
    s._on_event = lambda side, kind, data: events.append((kind, data))
    s.pause()
    assert (s.outgoing.mode, s.incoming.mode) == (PAUSED, TRANSLATING)
    assert ("status", {"status": "paused"}) in events
    s.resume()
    assert (s.outgoing.mode, s.incoming.mode) == (TRANSLATING, TRANSLATING)


def test_session_offline_passthrough_then_recovers():
    async def go():
        s = make_session()
        up = {"value": False}

        async def probe(timeout=2.0):
            return up["value"]

        async def stt_reachable(lang="en"):
            return None

        s.client.probe, s.client.stt_reachable = probe, stt_reachable
        import mozhi.engine.session as session_mod

        session_mod.RETRY_DELAYS_S = (0.05,)
        s._on_failure({"retryable": True, "error": "STT connect failed"})
        assert not s.online and s.status == "offline"
        assert (s.outgoing.mode, s.incoming.mode) == (PASSTHROUGH, PASSTHROUGH)
        assert not s.gate.enabled and "offline" in s.active_warnings
        await asyncio.sleep(0.2)
        assert not s.online  # still down
        up["value"] = True
        await asyncio.sleep(0.2)
        return s

    import mozhi.engine.session as session_mod

    saved = session_mod.RETRY_DELAYS_S
    try:
        s = asyncio.run(go())
    finally:
        session_mod.RETRY_DELAYS_S = saved
    assert s.online and s.status == "listening"
    assert (s.outgoing.mode, s.incoming.mode) == (TRANSLATING, TRANSLATING)
    assert s.gate.enabled and "offline" not in s.active_warnings
    assert s.offline_periods[0]["seconds"] is not None


def test_session_offline_keeps_host_pause():
    s = make_session()
    s.pause()
    s.online = False
    s._apply_modes()
    # paused host: their mic must not go into the call, even in pass-through
    assert (s.outgoing.mode, s.incoming.mode) == (PAUSED, PASSTHROUGH)


def test_non_retryable_failure_stays_online():
    s = make_session()
    s._on_failure({"retryable": False, "error": "400 bad request"})
    assert s.online


def test_headphones_lost_pauses_both_sides():
    async def go():
        s = make_session()
        await s._headphones_seen(False)
        return s

    s = asyncio.run(go())
    assert (s.outgoing.mode, s.incoming.mode) == (PAUSED, PAUSED)
    assert s.status == "headphones" and s.active_warnings["headphones_lost"]["level"] == "block"


def test_warnings_are_deduplicated_and_cleared():
    s = make_session()
    events = []
    s._on_event = lambda side, kind, data: events.append(kind)
    s._warn("speakers_on", "on", action="mute_speakers")
    s._warn("speakers_on", "on", action="mute_speakers")
    s._clear_warning("speakers_on")
    s._clear_warning("speakers_on")
    assert events == ["warning", "warning_cleared"]


def test_tone_goes_into_the_call_only_when_quiet():
    from mozhi.features.cues import TONE_S, translating_tone

    tone = translating_tone(24000)
    assert len(tone) == int(24000 * TONE_S) and np.abs(tone).max() < 0.07
    assert abs(tone[0]) < 1e-3 and abs(tone[-1]) < 1e-3  # no click
    s = make_session()
    sink = RecSink()
    s._cable = sink
    s._play_tone()
    assert len(sink.audio) == 1
    sink._queued = 1.0
    s._play_tone()  # a translation is already playing: no tone
    s.pause()
    s._play_tone()
    assert len(sink.audio) == 1
    s2 = make_session(translating_tone=False)
    s2._cable = RecSink()
    s2._play_tone()
    assert s2._cable.audio == []


# ---- call-app devices (from audio sessions) ----


def test_call_app_using_real_mic_is_flagged():
    found = call_app_problems(
        [
            CallAppAudio("Chrome", "capture", "Microphone Array (Intel® Smart Sound)", True),
            CallAppAudio("Chrome", "render", "Speakers (Realtek(R) Audio)", True),
        ]
    )
    assert [k for k, _ in found] == ["call_app_mic:Chrome"]
    assert "CABLE Output" in found[0][1]


def test_call_app_speaker_on_cable_input_is_flagged():
    found = call_app_problems(
        [
            CallAppAudio("Zoom", "capture", "CABLE Output (VB-Audio Virtual Cable)", True),
            CallAppAudio("Zoom", "render", "CABLE Input (VB-Audio Virtual Cable)", True),
        ]
    )
    assert [k for k, _ in found] == ["call_app_speaker:Zoom"]


def test_correct_or_inactive_call_app_sessions_pass():
    assert (
        call_app_problems(
            [
                CallAppAudio("Chrome", "capture", "CABLE Output (VB-Audio Virtual Cable)", True),
                CallAppAudio("Chrome", "capture", "Microphone Array", False),  # old, inactive
                CallAppAudio("Chrome", "render", "Speakers (Realtek(R) Audio)", True),
            ]
        )
        == []
    )


# ---- pre-call check (pure rules) ----


def _eps(*extra):
    from mozhi.audio.devices import Endpoint, Flow

    base = [
        Endpoint("{0.0.0.1}.a", "CABLE Input (VB-Audio Virtual Cable)", Flow.RENDER),
        Endpoint("{0.0.1.1}.b", "CABLE Output (VB-Audio Virtual Cable)", Flow.CAPTURE),
        Endpoint("{0.0.0.1}.c", "Speakers (Realtek(R) Audio)", Flow.RENDER, "HDAUDIO"),
        Endpoint("{0.0.1.1}.d", "Microphone Array (Intel Smart Sound)", Flow.CAPTURE),
        Endpoint("{0.0.0.1}.e", "Headphones (Rowdy's AirPods)", Flow.RENDER, "BTHENUM"),
    ]
    return base + list(extra)


def _facts(**kw):
    from mozhi.engine.precheck import Facts

    args = dict(
        endpoints=_eps(),
        mic="Microphone Array",
        headphones="AirPods",
        laptop_speakers="Realtek",
        speakers_muted=True,
        windows_build=26300,
    )
    args.update(kw)
    return Facts(**args)


def _levels(checks):
    return {c.id: c.level for c in checks}


def test_precheck_all_good():
    from mozhi.engine.precheck import blocked, evaluate

    checks = evaluate(_facts())
    assert not blocked(checks)
    assert set(_levels(checks).values()) == {"pass"}


def test_precheck_blocks():
    from mozhi.engine.precheck import KEY_REFUSED, blocked, evaluate

    no_cable = [e for e in _eps() if "CABLE" not in e.name]
    cases = {
        "cable": _facts(endpoints=no_cable),
        "headphones": _facts(headphones="Sony WH"),
        "mic": _facts(mic="CABLE Output"),
        "key": _facts(key=KEY_REFUSED),
        "windows": _facts(windows_build=18363),
        "languages": _facts(you_speak="ta", they_speak="ta"),
    }
    for cid, facts in cases.items():
        checks = evaluate(facts)
        assert blocked(checks) and _levels(checks)[cid] == "block", cid


def test_precheck_warnings():
    from mozhi.audio.devices import Endpoint, Flow
    from mozhi.engine.precheck import blocked, evaluate

    checks = evaluate(_facts(speakers_muted=False, other_apps=["Spotify"]))
    levels = _levels(checks)
    assert levels["speakers"] == "warn" and levels["other_apps"] == "warn"
    assert next(c for c in checks if c.id == "speakers").action == "mute_speakers"
    assert "Spotify" in next(c.text for c in checks if c.id == "other_apps")
    assert not blocked(checks)
    # Bluetooth hands-free mic
    bt = Endpoint("{0.0.1.1}.f", "Headset (AirPods Hands-Free)", Flow.CAPTURE, "BTHHFENUM")
    assert _levels(evaluate(_facts(endpoints=_eps(bt), mic="Hands-Free")))["mic"] == "warn"


def test_precheck_wired_headphones_share_the_speakers():
    from mozhi.engine.precheck import evaluate

    checks = evaluate(_facts(headphones="Realtek", speakers_muted=False))
    levels = _levels(checks)
    assert levels["headphones"] == "warn" and "speakers" not in levels
    assert "wired headphones" in next(c.text for c in checks if c.id == "headphones")


def test_precheck_call_app_devices():
    from mozhi.engine.precheck import evaluate

    audio = [CallAppAudio("Chrome", "capture", "Microphone Array (Intel Smart Sound)", True)]
    assert _levels(evaluate(_facts(call_app_audio=audio)))["call_app_mic:Chrome"] == "block"


# ---- UI bridge ----


def test_mask_key_never_shows_the_middle():
    from mozhi.ui.bridge import mask_key

    assert mask_key("sk_abcdefghijklmnop1234") == "sk_…1234"
    assert mask_key("") == "" and mask_key(None) == ""
    assert mask_key("short") == "…"


def test_caption_mapper_builds_one_caption_per_turn():
    from mozhi.ui.bridge import CaptionMapper

    out = []
    m = CaptionMapper("en", "ta", out.append)
    m.handle("you", "speech_start", {"turn": 1})
    m.handle("you", "partial", {"turn": 1, "text": "can we"})
    m.handle("you", "speech_end", {"turn": 1})
    m.handle("you", "text", {"turn": 1, "source": "Can we meet?", "target": "சந்திக்கலாமா?"})
    m.handle("you", "voice_start", {"turn": 1})
    m.handle(
        "you", "turn_done", {"turn": 1, "source_text": "Can we meet?", "target_text": "சந்திக்கலாமா?"}
    )
    assert [c["state"] for c in out] == [
        "listening",
        "listening",
        "translating",
        "translating",
        "speaking",
        "done",
    ]
    last = out[-1]
    assert last["id"] == "you-1" and last["source_lang"] == "en" and last["target_lang"] == "ta"
    assert last["source"] == "Can we meet?" and last["note"] == ""


def test_caption_mapper_notes_and_empty_turns():
    from mozhi.ui.bridge import CaptionMapper

    out = []
    m = CaptionMapper("en", "ta", out.append)
    m.handle("them", "speech_start", {"turn": 3})
    m.handle("them", "turn_done", {"turn": 3, "source_text": "", "target_text": ""})
    assert out[-1]["state"] == "empty"  # noise: removed from the window
    m.handle("them", "speech_start", {"turn": 4})
    m.handle(
        "them",
        "turn_done",
        {"turn": 4, "source_text": "x y z", "target_text": "a b c", "dropped": "echo"},
    )
    assert "own voice" in out[-1]["note"] and out[-1]["source_lang"] == "ta"
    m.handle("them", "catching_up", {"active": True})
    assert out[-1] == {"type": "catching_up", "side": "them", "active": True}


def test_api_save_settings_ignores_unknown_keys_and_merges():
    from mozhi import config
    from mozhi.ui.bridge import Api, EventPump

    api = Api(EventPump())
    api.save_settings({"devices": {"mic": "Microphone Array"}, "evil": 1})
    s = config.load_settings()
    assert s["devices"]["mic"] == "Microphone Array" and s["devices"]["headphones"] is None
    assert "evil" not in s


def test_api_only_opens_known_urls_and_call_folders(tmp_path, monkeypatch):
    from mozhi.ui import bridge

    opened = []
    monkeypatch.setattr(bridge.webbrowser, "open", opened.append)
    api = bridge.Api(bridge.EventPump())
    assert api.open_url(bridge.VB_CABLE_URL) and opened == [bridge.VB_CABLE_URL]
    assert not api.open_url("https://example.com/") and len(opened) == 1
    assert not api.open_folder(str(tmp_path))  # not a Mozhi call folder
    assert not api.open_folder("C:/Windows")


def test_state_never_includes_the_key(monkeypatch):
    from mozhi.ui import bridge

    monkeypatch.setattr(bridge.secrets, "load_api_key", lambda: "sk_secretsecretsecret9876")
    state = bridge.Api(bridge.EventPump()).get_state()
    assert "secretsecret" not in str(state) and state["key_masked"] == "sk_…9876"


def test_call_app_playing_into_mozhis_headphones_is_flagged():
    sessions = [
        CallAppAudio("Chrome", "capture", "CABLE Output (VB-Audio Virtual Cable)", True),
        CallAppAudio("Chrome", "render", "Headphones (Rowdy\u2019s AirPods)", True),
    ]
    found = call_app_problems(sessions, headphones="Headphones (Rowdy\u2019s AirPods)")
    assert [k for k, _ in found] == ["call_app_speaker:Chrome"]
    assert "untranslated" in found[0][1]
    assert call_app_problems(sessions) == []  # wired: headphones are the speakers


def test_precheck_flags_call_app_on_headphones():
    from mozhi.engine.precheck import evaluate

    audio = [CallAppAudio("Chrome", "render", "Headphones (Rowdy's AirPods)", True)]
    assert _levels(evaluate(_facts(call_app_audio=audio)))["call_app_speaker:Chrome"] == "warn"


# ---- default devices during a call ----


def test_plan_switch_changes_only_roles_not_on_target():
    from mozhi.audio.defaults import ROLES, plan_switch
    from mozhi.audio.devices import Flow, Role

    now = {
        (Flow.RENDER, Role.CONSOLE): "airpods",
        (Flow.RENDER, Role.MULTIMEDIA): "airpods",
        (Flow.RENDER, Role.COMMUNICATIONS): "speakers",
        (Flow.CAPTURE, Role.CONSOLE): "mic",
        (Flow.CAPTURE, Role.MULTIMEDIA): "mic",
        (Flow.CAPTURE, Role.COMMUNICATIONS): "airpods-hf",
    }
    previous, changes = plan_switch(
        {Flow.RENDER: "speakers", Flow.CAPTURE: "cable-out"}, lambda f, r: now[(f, r)]
    )
    assert len(changes) == 5 and len(previous) == 5
    assert ("render", int(Role.COMMUNICATIONS), "speakers") not in previous
    assert ("capture", int(Role.COMMUNICATIONS), "airpods-hf") in previous
    assert len(ROLES) == 3
    # nothing to point at (speakers not found): output left alone
    _, changes = plan_switch(
        {Flow.RENDER: None, Flow.CAPTURE: "cable-out"}, lambda f, r: now[(f, r)]
    )
    assert all(target == "cable-out" for target, _ in changes)


def test_switch_and_restore_round_trip(monkeypatch):
    from mozhi.audio import defaults, devices
    from mozhi.audio.devices import Flow

    state = {(Flow.RENDER, r): "airpods" for r in defaults.ROLES}
    state |= {(Flow.CAPTURE, r): "mic" for r in defaults.ROLES}

    def set_default(endpoint_id, roles):
        flow = Flow.CAPTURE if endpoint_id == "cable-out" or endpoint_id == "mic" else Flow.RENDER
        for r in roles:
            state[(flow, r)] = endpoint_id

    monkeypatch.setattr(devices, "get_default", lambda f, r: state[(f, r)])
    monkeypatch.setattr(devices, "set_default", set_default)
    monkeypatch.setattr(devices, "endpoint_active", lambda i: True)
    previous = defaults.switch("speakers", "cable-out")
    assert set(state.values()) == {"speakers", "cable-out"}
    assert defaults._state_path().exists()  # crash-safe record
    defaults.restore(previous)
    assert set(state.values()) == {"airpods", "mic"}
    assert not defaults._state_path().exists()


def test_leftover_switch_is_restored_at_start(monkeypatch):
    from mozhi.audio import defaults, devices

    calls = []
    monkeypatch.setattr(devices, "set_default", lambda i, roles: calls.append((i, roles)))
    monkeypatch.setattr(devices, "endpoint_active", lambda i: i != "gone")
    defaults._save([("render", 0, "airpods"), ("render", 2, "gone")])
    assert defaults.restore_leftover() == 1 and calls[0][0] == "airpods"
    assert defaults.restore_leftover() == 0  # file removed
