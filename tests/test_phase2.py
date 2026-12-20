"""Phase 2: routing, VAD segmenter, resampler, secrets, Sarvam request builders, pipeline."""

from __future__ import annotations

import asyncio
import base64
import json
import time

import numpy as np
import pytest

from mozhi.audio.resample import StreamResampler, float_to_pcm16, pcm16_to_float, resample
from mozhi.engine import routing
from mozhi.engine.vad import FRAME, FRAME_SECONDS, EventKind, FrameChunker, Segmenter
from mozhi.sarvam import client as sc

# ---- routing ----


@pytest.mark.parametrize(
    ("you", "they", "out_steps", "in_steps"),
    [
        ("en", "ta", 3, 2),
        ("en", "hi", 3, 2),
        ("ta", "en", 2, 3),
        ("hi", "en", 2, 3),
        ("ta", "hi", 3, 3),
        ("hi", "ta", 3, 3),
    ],
)
def test_routing_table(you, they, out_steps, in_steps):
    out, inc = routing.plan(you, they)
    assert (out.source, out.target) == (you, they)
    assert (inc.source, inc.target) == (they, you)
    assert len(out.steps) == out_steps and len(inc.steps) == in_steps
    for d in (out, inc):
        assert d.stt_mode == ("translate" if d.target == "en" else "transcribe")
        assert d.needs_translate == (d.target != "en")


def test_hindi_tamil_goes_direct():
    out, _ = routing.plan("hi", "ta")
    assert out.describe() == "STT (hi) -> Translate hi->ta -> TTS ta"


@pytest.mark.parametrize(("you", "they"), [("en", "en"), ("en", "fr"), ("xx", "ta")])
def test_routing_rejects_bad_pairs(you, they):
    with pytest.raises(ValueError):
        routing.plan(you, they)


# ---- VAD segmenter (synthetic probabilities) ----


def run_segmenter(probs, seg=None):
    seg = seg or Segmenter()
    events = []
    for i, p in enumerate(probs):
        frame = np.full(FRAME, i, dtype=np.float32)  # frame number in every sample
        for e in seg.feed(frame, p):
            events.append((i, e))
    return events


def frames(seconds):
    return round(seconds / FRAME_SECONDS)


def test_segmenter_needs_three_voiced_frames():
    events = run_segmenter([0.0] * 5 + [0.9, 0.9, 0.1] + [0.0] * 30)
    assert events == []


def test_segmenter_turn_with_preroll_and_pause_end():
    probs = [0.0] * 20 + [0.9] * frames(1.0) + [0.0] * frames(1.0)
    events = run_segmenter(probs)
    kinds = [e.kind for _, e in events]
    assert kinds[0] is EventKind.START and kinds.count(EventKind.END) == 1
    start_i, start = events[0]
    assert start_i == 22  # third voiced frame
    # pre-roll: 300 ms (10 frames) ending with the confirming frame
    first_frame = int(start.audio[0])
    assert len(start.audio) == 10 * FRAME and first_frame == 13
    end_i, end = events[-1]
    assert end.reason == "pause"
    assert end.trailing_silence_s == pytest.approx(frames(0.7) * FRAME_SECONDS, abs=FRAME_SECONDS)
    assert end_i - (20 + frames(1.0)) + 1 == Segmenter()._end_frames


def test_segmenter_soft_frames_do_not_end_turn():
    # 0.4 is under the start threshold but over the end threshold: still speech
    probs = [0.9] * 5 + [0.4] * frames(2.0) + [0.0] * frames(1.0)
    ends = [e for _, e in run_segmenter(probs) if e.kind is EventKind.END]
    assert len(ends) == 1 and ends[0].reason == "pause"


def test_segmenter_splits_long_speech_at_short_pause():
    probs = [0.9] * frames(9.0) + [0.0] * frames(0.35) + [0.9] * frames(2.0) + [0.0] * frames(1.0)
    ends = [e.reason for _, e in run_segmenter(probs) if e.kind is EventKind.END]
    assert ends == ["split", "pause"]


def test_segmenter_hard_max_without_pause():
    probs = [0.9] * frames(16.0)
    ends = [e.reason for _, e in run_segmenter(probs) if e.kind is EventKind.END]
    assert ends == ["max"]


def test_frame_chunker_keeps_remainder():
    c = FrameChunker()
    assert c.push(np.zeros(300)) == []
    out = c.push(np.arange(800, dtype=np.float32))
    assert len(out) == 2 and all(len(f) == FRAME for f in out)  # 1100 samples -> 2 frames
    assert out[1][-1] == 723  # remainder of 76 samples is kept
    out = c.push(np.zeros(FRAME))
    assert len(out) == 1  # 76 + 512 = 588 -> one frame


# ---- real Silero on Windows' voice ----


def test_silero_finds_speech_in_sapi_voice():
    pytest.importorskip("onnxruntime")
    from routing_tests import speech  # tools/ is on the path via conftest

    from mozhi.engine.vad import VoiceDetector

    a, sr = speech("Can you confirm the price per unit?")
    x = resample(a, sr, 16000)
    x = np.concatenate([np.zeros(16000, np.float32), x, np.zeros(20000, np.float32)])
    det = VoiceDetector()
    events = []
    for i in range(0, len(x), 320):
        events += [e.kind for e in det.process(x[i : i + 320])]
    assert events.count(EventKind.START) == 1 and events.count(EventKind.END) == 1
    det2 = VoiceDetector()
    quiet = [e for i in range(0, 48000, 320) for e in det2.process(np.zeros(320, np.float32))]
    assert quiet == []


# ---- resampler ----


def test_stream_resampler_matches_rate_and_keeps_tone():
    sr = 48000
    t = np.arange(sr) / sr
    tone = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    rs = StreamResampler(sr, 16000)
    blocks = [rs.process(tone[i : i + 960]) for i in range(0, sr, 960)]
    blocks.append(rs.process(np.zeros(0, np.float32), last=True))
    out = np.concatenate(blocks)
    assert abs(len(out) - 16000) <= 2
    mid = out[2000:14000]
    assert np.sqrt(np.mean(mid**2)) == pytest.approx(0.5 / np.sqrt(2), rel=0.01)
    spectrum = np.abs(np.fft.rfft(mid * np.hanning(len(mid))))
    assert np.fft.rfftfreq(len(mid), 1 / 16000)[spectrum.argmax()] == pytest.approx(440, abs=2)


def test_stream_resampler_passthrough_and_stereo():
    rs = StreamResampler(16000, 16000)
    stereo = np.ones((100, 2), np.float32)
    assert rs.process(stereo).shape == (100,)


def test_pcm16_round_trip():
    x = np.array([0.0, 0.5, -0.5, 1.2, -1.2], np.float32)
    y = pcm16_to_float(float_to_pcm16(x))
    assert np.allclose(y, np.clip(x, -1, 1), atol=1e-4)


# ---- secrets (DPAPI) ----


def test_secrets_round_trip(monkeypatch):
    from mozhi import config, secrets
    from mozhi.logging_setup import redact

    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    assert secrets.load_api_key() is None
    secrets.save_api_key("  sk_test_abcdefgh12345  ")
    raw = config.secrets_path().read_bytes()
    assert b"sk_test" not in raw  # stored encrypted
    assert secrets.load_api_key() == "sk_test_abcdefgh12345"
    assert "sk_test_abcdefgh12345" not in redact("key is sk_test_abcdefgh12345")
    monkeypatch.setenv("SARVAM_API_KEY", "sk_env_override_999")
    assert secrets.load_api_key() == "sk_env_override_999"
    secrets.delete_api_key()
    assert not config.secrets_path().exists()


def test_dpapi_rejects_tampered_blob():
    from mozhi import secrets

    blob = bytearray(secrets.protect(b"hello"))
    blob[-5] ^= 0xFF
    with pytest.raises(OSError):
        secrets.unprotect(bytes(blob))


# ---- Sarvam request builders ----


def test_translate_body():
    b = sc.translate_body("hi", "en", "ta")
    assert b["source_language_code"] == "en-IN" and b["target_language_code"] == "ta-IN"
    assert b["model"] == "mayura:v1" and b["mode"] == "modern-colloquial"


def test_tts_body_defaults():
    b = sc.tts_body("வணக்கம்", "ta")
    assert b["model"] == "bulbul:v4-flash" and b["output_audio_codec"] == "linear16"
    assert b["speaker"] == sc.DEFAULT_VOICES["ta"] and b["speech_sample_rate"] == 24000
    with pytest.raises(ValueError):
        sc.tts_body("x", "fr")


def test_stt_url():
    url = sc.stt_url("ta", "translate")
    for part in (
        "language_code=ta-IN",
        "model=saaras%3Av4",
        "mode=translate",
        "endpointing=manual",
        "sample_rate=16000",
    ):
        assert part in url
    with pytest.raises(ValueError):
        sc.stt_url("ta", "nonsense")


def test_audio_messages_chunking():
    pcm = bytes(range(256)) * 30  # 7680 bytes
    msgs = [json.loads(m) for m in sc.audio_messages(pcm)]
    assert [m["event"] for m in msgs] == ["audio_input"] * 3
    joined = b"".join(base64.b64decode(m["audio"]) for m in msgs)
    assert joined == pcm and len(base64.b64decode(msgs[0]["audio"])) == 3200


def test_split_text_respects_limit():
    text = "One sentence here. " * 100
    pieces = sc.split_text(text, 200)
    assert all(len(p) <= 200 for p in pieces)
    assert " ".join(pieces).split() == text.split()
    assert sc.split_text("short", 200) == ["short"]


def test_error_for_status():
    assert isinstance(sc.error_for_status(403, ""), sc.AuthError)
    assert isinstance(sc.error_for_status(402, ""), sc.CreditsError)
    assert sc.error_for_status(429, "").retryable and sc.error_for_status(503, "").retryable
    assert not sc.error_for_status(400, "").retryable


def test_transcript_text_shapes():
    assert sc.transcript_text({"event": "transcript.final", "text": "a"}) == "a"
    assert sc.transcript_text({"type": "data", "data": {"transcript": "b"}}) == "b"
    assert sc.transcript_text({}) == ""


def test_usage_cost():
    u = sc.Usage(stt_seconds=60, translate_chars=1000, tts_chars=500)
    assert u.cost_inr() == pytest.approx(0.49 + 2.0 + 1.0)


# ---- pipeline with a fake Sarvam ----


class FakeSession:
    def __init__(self, lang, mode, on_partial, delay):
        self.lang, self.mode, self.on_partial, self.delay = lang, mode, on_partial, delay
        self.bytes = 0
        self.last_partial = ""

    async def open(self):
        await asyncio.sleep(0.01)

    async def speech_start(self):
        pass

    async def send_audio(self, pcm):
        self.bytes += len(pcm)
        self.last_partial = f"partial {self.lang}"
        if self.on_partial:
            self.on_partial(self.last_partial)

    async def finish(self):
        await asyncio.sleep(self.delay)
        secs = self.bytes / 2 / 16000
        return f"{self.mode} {secs:.0f}s"

    async def close(self):
        pass


class FakeClient:
    def __init__(self, stt_delays):
        self.stt_delays = list(stt_delays)
        self.spoken: list[str] = []
        self.usage = sc.Usage()

    def stt_session(self, lang, mode, on_partial=None):
        return FakeSession(lang, mode, on_partial, self.stt_delays.pop(0))

    async def translate(self, text, source, target, mode=None):
        await asyncio.sleep(0.01)
        return f"[{target}] {text}"

    async def tts_stream(self, text, lang, speaker=None, sample_rate=24000):
        self.spoken.append(text)
        for _ in range(3):
            await asyncio.sleep(0.005)
            yield float_to_pcm16(np.full(2400, 0.1, np.float32))


class FakeSource:
    """Speech-like noise for the scripted seconds, silence otherwise; real-time paced."""

    def __init__(self, script, samplerate=16000):
        self.samplerate = samplerate
        self.script = script  # list of (seconds, voiced)
        self.audio = np.concatenate(
            [
                (
                    np.random.default_rng(0).standard_normal(int(s * samplerate))
                    * (0.2 if v else 0)
                ).astype(np.float32)
                for s, v in script
            ]
        )
        self.pos, self.t0 = 0, time.perf_counter()

    def read(self):
        due = int((time.perf_counter() - self.t0) * self.samplerate * 4)  # 4x real time
        block = self.audio[self.pos : due]
        self.pos = max(self.pos, min(due, len(self.audio)))
        return block

    def voiced_at(self, sample):
        t = 0
        for s, v in self.script:
            t += int(s * self.samplerate)
            if sample < t:
                return v
        return False


class FakeSink:
    samplerate = 24000

    def __init__(self):
        self.chunks = 0
        self.play_start_time = 0.0

    def enqueue(self, audio):
        if not self.chunks:
            self.play_start_time = time.perf_counter()
        self.chunks += 1

    def queued_seconds(self):
        return 0.0


class ProbVad:
    """Stands in for Silero: loud frames are speech."""

    def __call__(self, frame):
        return 0.95 if np.abs(frame).mean() > 0.01 else 0.02


async def run_fake_pipeline(direction, stt_delays):
    from mozhi.engine.pipeline import Pipeline

    client = FakeClient(stt_delays)
    source = FakeSource([(0.3, False), (1.0, True), (1.0, False), (1.0, True), (1.5, False)])
    sink = FakeSink()
    events = []
    p = Pipeline(direction, client, source, [sink], on_event=lambda k, d: events.append((k, d)))
    p._detector.vad = ProbVad()
    task = asyncio.create_task(p.run())
    while source.pos < len(source.audio):
        await asyncio.sleep(0.02)
    await p.drain(5)
    p.stop()
    await task
    return p, client, sink, events


def test_pipeline_plays_turns_in_order_even_if_second_finishes_first():
    # turn 1's STT is slow, turn 2's is fast: turn 1 must still be spoken first
    direction = routing.Direction("en", "ta")
    p, client, sink, events = asyncio.run(run_fake_pipeline(direction, [0.6, 0.0]))
    assert len(p.turns) == 2
    assert [t.split("]")[0] for t in client.spoken] == ["[ta", "[ta"]
    texts = [d["target"] for k, d in events if k == "text"]
    assert len(texts) == 2
    done = [d["turn"] for k, d in events if k == "turn_done"]
    assert done == [1, 2]
    for t in p.turns:
        m = t.metrics()
        assert m["delay_ms"] is not None and m["delay_ms"] > 0
        assert t.source_text.startswith("transcribe") and t.target_text.startswith("[ta]")
        assert 1.5 < t.speech_seconds < 2.3  # 1 s of speech + 0.3 s pre-roll + 0.7 s trailing quiet


def test_pipeline_translate_mode_skips_translate():
    direction = routing.Direction("ta", "en")
    p, client, sink, events = asyncio.run(run_fake_pipeline(direction, [0.0, 0.0]))
    for t in p.turns:
        assert t.target_text.startswith("translate")  # straight from STT
        assert t.source_text == "partial ta"  # source words from partials
        assert t.t_translated == t.t_stt_final


def test_pipeline_stops_on_bad_key():
    from mozhi.engine.pipeline import Pipeline

    class BadClient(FakeClient):
        def stt_session(self, lang, mode, on_partial=None):
            s = super().stt_session(lang, mode, on_partial)

            async def refuse():
                raise sc.AuthError("API key refused (403)")

            s.open = refuse
            return s

    async def go():
        client = BadClient([0.0, 0.0])
        source = FakeSource([(0.3, False), (1.0, True), (3.0, False)])
        p = Pipeline(routing.Direction("en", "ta"), client, source, [FakeSink()])
        p._detector.vad = ProbVad()
        await asyncio.wait_for(p.run(), 10)  # returns by itself after the fatal error
        return p, client

    p, client = asyncio.run(go())
    assert isinstance(p.fatal, sc.AuthError)
    assert client.spoken == [] and p.turns[0].error
