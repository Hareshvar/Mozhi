"""Phase 3: echo gate, echo text check, queue cap, caption STT, transcript, session wiring."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

import numpy as np
import pytest
from test_phase2 import FakeClient, FakeSink, FakeSource, ProbVad

from mozhi.engine import routing
from mozhi.engine.gating import EchoGate, EchoTextFilter, GatedSource, similarity
from mozhi.engine.pipeline import MISSED_SPEECH, Pipeline
from mozhi.storage.calls import CallRecord


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class OutSink:
    def __init__(self):
        self.queued = 0.0
        self.last_sound_time = 0.0

    def queued_seconds(self):
        return self.queued


# ---- echo gate ----


def test_gate_closed_while_playing_and_for_tail():
    clock, sink = Clock(), OutSink()
    gate = EchoGate(sink, tail_s=1.0, clock=clock)
    assert not gate.closed()  # nothing ever played
    sink.queued = 2.0
    assert gate.closed()
    sink.queued, sink.last_sound_time = 0.0, 100.0
    clock.t = 100.5
    assert gate.closed()  # inside the tail
    clock.t = 101.01
    assert not gate.closed()


class ListSource:
    samplerate = 48000

    def __init__(self, blocks):
        self.blocks = list(blocks)

    def read(self):
        return self.blocks.pop(0) if self.blocks else np.zeros(0, np.float32)


def test_gated_source_silences_and_counts():
    clock, sink = Clock(), OutSink()
    gate = EchoGate(sink, clock=clock)
    block = np.full((480, 2), 0.1, np.float32)
    src = GatedSource(ListSource([block, block]), gate)
    sink.queued = 1.0
    out = src.read()
    assert out.shape == block.shape and not out.any() and src.gated
    assert src.gated_seconds == pytest.approx(0.01)
    sink.queued, sink.last_sound_time, clock.t = 0.0, 0.0, 200.0
    assert np.allclose(src.read(), 0.1) and not src.gated


def test_gated_source_wired_gain():
    src = GatedSource(ListSource([np.full(100, 0.01, np.float32)]), None, gain_db=16.5)
    assert src.read()[0] == pytest.approx(0.01 * 10 ** (16.5 / 20), rel=1e-4)


# ---- echo text check (examples measured with real Sarvam round trips) ----


def test_similarity_basics():
    assert similarity("Send the invoice today.", "send the INVOICE today") == 1.0
    assert similarity("", "anything") == 0.0
    assert similarity("வணக்கம் சார்", "வணக்கம் சார்") == 1.0


def test_echo_filter_catches_near_verbatim_echo_only():
    clock = Clock()
    f = EchoTextFilter(clock=clock)
    f.remember("Please send the invoice to our accounts team today.")
    f.remember("Okay, send the truck at ten tomorrow morning.")
    assert f.is_echo("Send the invoice to our accounts team today.")  # 0.94
    assert f.is_echo("Okay, send the truck tomorrow morning.")  # 0.86
    # A real reply that repeats the host (measured 0.67) must not be dropped
    assert not f.is_echo("Can you send the truck at 10 AM tomorrow morning?")
    assert not f.is_echo("Today, 450 boxes arrived, but 30 boxes are damaged.")
    assert not f.is_echo("Okay sure")  # too short to judge


def test_echo_filter_forgets_after_window():
    clock = Clock()
    f = EchoTextFilter(window_s=10, clock=clock)
    f.remember("Please send the invoice to our accounts team today.")
    clock.t += 11
    assert not f.is_echo("Please send the invoice to our accounts team today.")


# ---- pipeline: queue cap, turn filter, captions ----


class SlowSink(FakeSink):
    """Reports audio still queued, as if a long translation were playing."""

    def __init__(self, queued):
        super().__init__()
        self.queued = queued

    def queued_seconds(self):
        return self.queued


async def run_script(direction, script, **kwargs):
    client = FakeClient([0.0] * 20)
    source = FakeSource(script)
    sink = kwargs.pop("sink", FakeSink())
    events = []
    p = Pipeline(
        direction, client, source, [sink], on_event=lambda k, d: events.append((k, d)), **kwargs
    )
    p._detector.vad = ProbVad()
    task = asyncio.create_task(p.run())
    while source.pos < len(source.audio):
        await asyncio.sleep(0.02)
    await p.drain(5)
    p.stop()
    await task
    return p, client, events


TWO_TURNS = [(0.3, False), (1.0, True), (1.0, False), (1.0, True), (1.5, False)]


def test_turn_filter_drops_without_speaking():
    direction = routing.Direction("ta", "en")
    p, client, events = asyncio.run(
        run_script(direction, TWO_TURNS, turn_filter=lambda t: "echo" if t.index == 1 else None)
    )
    assert [t.dropped for t in p.turns] == ["echo", ""]
    assert len(client.spoken) == 1
    assert any(k == "dropped" and d["reason"] == "echo" for k, d in events)
    done = [d for k, d in events if k == "turn_done"]
    assert done[0]["dropped"] == "echo" and done[0]["delay_ms"] is None


def test_queue_cap_skips_oldest_when_behind():
    direction = routing.Direction("ta", "en")
    # 25 s of translation still queued to play, plus a ~2 s turn waiting: over a 26 s cap
    p, client, events = asyncio.run(
        run_script(direction, TWO_TURNS, sink=SlowSink(25.0), max_backlog_s=26.0)
    )
    assert any(k == "missed" for k, _ in events)
    assert p.turns[0].dropped == "missed"
    assert len(client.spoken) == len(p.turns) - sum(1 for t in p.turns if t.dropped)
    # under the cap, nothing is skipped
    p, client, _ = asyncio.run(
        run_script(direction, TWO_TURNS, sink=SlowSink(5.0), max_backlog_s=26.0)
    )
    assert [t.dropped for t in p.turns] == ["", ""] and len(client.spoken) == 2
    assert MISSED_SPEECH == "[missed speech]"


def test_queue_cap_never_skips_a_lone_turn():
    direction = routing.Direction("ta", "en")
    # one 6 s sentence, longer than the cap, with nothing queued ahead of it
    script = [(0.3, False), (6.0, True), (1.5, False)]
    p, client, _ = asyncio.run(run_script(direction, script, sink=SlowSink(0.0), max_backlog_s=5))
    assert [t.dropped for t in p.turns] == [""] and len(client.spoken) == 1


def test_caption_stt_fills_source_text():
    direction = routing.Direction("ta", "en")
    p, client, events = asyncio.run(run_script(direction, TWO_TURNS, caption_stt=True))
    for t in p.turns:
        assert t.target_text.startswith("translate")  # the voice uses the translate final
        assert t.source_text.startswith("transcribe")  # captions use the caption final
    assert sum(1 for k, _ in events if k == "source_text") == 2


def test_caption_stt_off_for_transcribe_directions():
    p = Pipeline(
        routing.Direction("en", "ta"),
        FakeClient([]),
        FakeSource([(0.1, False)]),
        [FakeSink()],
        caption_stt=True,
    )
    assert p.caption_stt is False


def test_catching_up_events_when_turns_wait():
    direction = routing.Direction("ta", "en")
    _, _, events = asyncio.run(run_script(direction, TWO_TURNS, sink=SlowSink(0.0)))
    states = [d["active"] for k, d in events if k == "catching_up"]
    assert states == [] or states[-1] is False  # always ends caught up


# ---- transcript ----


def test_call_record_transcript_and_metrics(tmp_path):
    rec = CallRecord("en", "ta", datetime(2026, 12, 24, 10, 30), root=tmp_path)
    assert rec.dir.name == "2026-12-24_1030"
    rec.add_turn("You", "en", "ta", 1.0, "Can you confirm the price?", "price confirm பண்ண முடியுமா?")
    rec.add_turn("Them", "ta", "en", 2.0, "ஆமா சார்", "Yes sir")
    rec.add_turn("Them", "ta", "en", 3.0, "", "")  # noise: skipped
    rec.add_turn("Them", "ta", "en", 4.0, "x y z", "Send the invoice today.", dropped="echo")
    rec.end(datetime(2026, 12, 24, 10, 35))
    text = rec.transcript_path.read_text(encoding="utf-8")
    assert "You speak English · They speak Tamil" in text
    assert "· You** (English → Tamil)" in text and "· Them** (Tamil → English)" in text
    assert "price confirm பண்ண முடியுமா?" in text and "ஆமா சார்" in text
    assert "Mozhi's own voice coming back" in text
    assert "5.0 min, 3 turns" in text
    rec.write_metrics({"a": 1})
    assert json.loads(rec.metrics_path.read_text(encoding="utf-8")) == {"a": 1}
    second = CallRecord("en", "ta", datetime(2026, 12, 24, 10, 30), root=tmp_path)
    assert second.dir.name == "2026-12-24_1030-2"


# ---- session wiring (no devices) ----


def test_session_remembers_host_words_and_writes_turns(tmp_path):
    from mozhi.engine.session import CallConfig, CallSession

    async def go():
        s = CallSession(CallConfig(), FakeClient([]))
        s.record = CallRecord("en", "ta", root=tmp_path)
        you, them = s._side_handler("you"), s._side_handler("them")
        you(
            "text",
            {
                "turn": 1,
                "source": "Please send the invoice to our accounts team today.",
                "target": "...",
            },
        )
        from mozhi.engine.pipeline import Turn

        echo = Turn(1, "ta->en", target_text="Send the invoice to our accounts team today.")
        reply = Turn(2, "ta->en", target_text="Yes, I will send it after lunch.")
        assert s._echo_check(echo) == "echo" and s._echo_check(reply) is None
        them(
            "turn_done",
            {
                "wall_start": 0,
                "source_text": "சரி",
                "target_text": "Okay",
                "dropped": "",
                "error": "",
            },
        )
        return s

    s = asyncio.run(go())
    assert "Okay" in s.record.transcript_path.read_text(encoding="utf-8")
    assert s.record.metrics_path.exists()
