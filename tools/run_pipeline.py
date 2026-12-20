"""Run one translation direction from the terminal and print each turn's timings.

Offline (no call needed): Windows' built-in voice speaks the sentences into the
pipeline in real time; the translation is collected in memory, and optionally
played on the headphones (--play) or saved for listening (--save PATH).

    python tools/run_pipeline.py offline --from en --to ta --play headphones
    python tools/run_pipeline.py offline --say "Can you confirm the price?" --save C:/tmp/out.wav

Live (Phase 2 call test): your mic -> translation -> CABLE Input, so the other
person on Meet hears the translation. Add --monitor to hear it yourself too.

    python tools/run_pipeline.py live --from en --to ta --monitor

Turn timings go to logs/pipeline_<mode>_<time>.json. Texts are included
(the log stays on this machine); audio is never written unless --save is given.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mozhi.audio.resample import float_to_pcm16, pcm16_to_float  # noqa: E402
from mozhi.engine.pipeline import Pipeline, RingSource, summarize, turn_record  # noqa: E402
from mozhi.engine.routing import LANGUAGE_NAMES, Direction  # noqa: E402
from mozhi.env import load_env  # noqa: E402
from mozhi.logging_setup import setup_logging  # noqa: E402
from mozhi.sarvam.client import TTS_RATE, SarvamClient  # noqa: E402
from mozhi.secrets import load_api_key  # noqa: E402

# Spoken by Sarvam's voice when the offline source is Tamil or Hindi
OTHER_SENTENCES = {
    "ta": [
        "வணக்கம் சார், நான் site-ல இருந்து பேசறேன்.",
        "இன்னைக்கு 450 boxes வந்துச்சு, ஆனா 30 boxes damage ஆயிருக்கு.",
        "நாளைக்கு காலைல பத்து மணிக்கு truck அனுப்ப முடியுமா?",
    ],
    "hi": [
        "नमस्ते सर, मैं गोदाम से बोल रहा हूँ।",
        "आज 450 डिब्बे आए, लेकिन 30 डिब्बे टूटे हुए हैं।",
        "क्या आप कल सुबह दस बजे ट्रक भेज सकते हैं?",
    ],
}
SPEAKER_VOICE = "aravind_ta_ads"  # a different voice from the translation's, to tell them apart

SENTENCES = [
    "Good morning. Thanks for taking the call.",
    "We need twelve hundred units of racking delivered to the dock by Friday.",
    "Can you confirm the price per unit?",
    "If the payment is made by the fifteenth, will you give a two percent discount?",
    "Please send the invoice to our accounts team today.",
]


class ArraySource:
    """Plays a buffer into the pipeline at real-time speed, then silence."""

    def __init__(self, audio: np.ndarray, samplerate: int):
        self.samplerate = samplerate
        self.audio = audio.astype(np.float32)
        self.pos = 0
        self.t0 = time.perf_counter()

    def read(self) -> np.ndarray:
        due = int((time.perf_counter() - self.t0) * self.samplerate)
        n = max(0, due - self.pos)
        start = self.pos
        self.pos += n
        block = self.audio[start : start + n]
        if len(block) < n:
            block = np.concatenate([block, np.zeros(n - len(block), np.float32)])
        return block

    @property
    def finished(self) -> bool:
        return self.pos >= len(self.audio)


class MemorySink:
    """Collects TTS audio and keeps time as if it were playing in real time."""

    def __init__(self, samplerate: int = TTS_RATE):
        self.samplerate = samplerate
        self.chunks: list[np.ndarray] = []
        self.play_start_time = 0.0
        self._play_end = 0.0

    def enqueue(self, audio: np.ndarray) -> None:
        now = time.perf_counter()
        if now >= self._play_end:
            self.play_start_time = now
            self._play_end = now
        self._play_end += len(audio) / self.samplerate
        self.chunks.append(audio)

    def queued_seconds(self) -> float:
        return max(0.0, self._play_end - time.perf_counter())

    def audio(self) -> np.ndarray:
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, np.float32)


def headphones_name(choice: str) -> str:
    var = {
        "bluetooth": "MOZHI_HEADPHONES_BLUETOOTH",
        "usb": "MOZHI_HEADPHONES_USB",
        "wired": "MOZHI_HEADPHONES_WIRED",
    }.get(choice)
    name = os.environ.get(var, "") if var else choice
    if not name:
        sys.exit(f"No headphones set for {choice!r} in .env")
    return name


def printer(kind: str, data: dict) -> None:
    if kind == "speech_start":
        print(f"\n[turn {data['turn']}] listening...")
    elif kind == "speech_end":
        print(f"[turn {data['turn']}] speech ended ({data['reason']})")
    elif kind == "source_text":
        print(f"[turn {data['turn']}]   heard (full): {data['source']}")
    elif kind == "text":
        print(f"[turn {data['turn']}]   heard: {data['source']}")
        print(f"[turn {data['turn']}]   says : {data['target']}")
    elif kind == "turn_failed":
        print(f"[turn {data['turn']}]   FAILED: {data['error']}")
    elif kind == "fatal":
        print(f"STOPPED: {data['error']}")
    elif kind == "turn_done" and data.get("delay_ms") is not None:
        d = data
        print(
            f"[turn {d['turn']}]   voice started {d['delay_ms'] / 1000:.2f} s after speech ended "
            f"(VAD wait {d['vad_wait_ms']}, STT {d['stt_ms']}, translate {d['translate_ms']}, "
            f"TTS first audio {d['tts_first_byte_ms']}, to playback {d['to_playback_ms']} ms)"
        )


def write_wav(path: Path, audio: np.ndarray, samplerate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(samplerate)
        w.writeframes(float_to_pcm16(audio))


class RunLog:
    """The run's JSON log, rewritten after every turn so a crash or closed window loses nothing."""

    def __init__(self, mode: str, args):
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        self.path = logs / f"pipeline_{mode}_{time.strftime('%Y%m%d_%H%M%S')}.json"
        self.mode, self.args = mode, args
        self.pipeline: Pipeline | None = None
        self.client: SarvamClient | None = None

    def write(self) -> Path:
        if self.pipeline is None or self.client is None:
            return self.path
        data = {
            "mode": self.mode,
            "direction": self.pipeline.label,
            "voice": self.args.voice,
            "summary": summarize(self.pipeline.turns),
            "usage": self.client.usage.as_dict(),
            "turns": [turn_record(t) for t in self.pipeline.turns],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        return self.path

    def on_event(self, kind: str, data: dict) -> None:
        printer(kind, data)
        if kind in ("turn_done", "fatal"):
            self.write()


def print_summary(pipeline: Pipeline, client: SarvamClient, log_path: Path) -> None:
    s = summarize(pipeline.turns)
    print("\n--- summary ---")
    if s.get("voiced_turns"):
        print(
            f"turns {s['voiced_turns']}, median delay {s['delay_median_ms'] / 1000:.2f} s, "
            f"90th percentile {s['delay_p90_ms'] / 1000:.2f} s, "
            f"within 3 s: {s['within_3s']}/{s['voiced_turns']}, failed {s['failed']}"
        )
    else:
        print("no turns were spoken")
    u = client.usage.as_dict()
    print(
        f"used: {u['stt_seconds']} s speech, {u['translate_chars']} chars translated, "
        f"{u['tts_chars']} chars spoken, about Rs {u['cost_inr']}"
    )
    print(f"log: {log_path}")


async def run_offline(args, direction: Direction, key: str) -> None:
    sink = MemorySink()
    async with SarvamClient(key) as client:
        await client.warm_up()
        if direction.source == "en":
            from routing_tests import speech  # Windows SAPI voice, rendered to memory

            speak = speech
            sentences = args.say or SENTENCES
        else:
            # Tamil or Hindi speech from Sarvam's voice, rendered to memory
            async def speak_async(text: str) -> tuple[np.ndarray, int]:
                chunks = [
                    c async for c in client.tts_stream(text, direction.source, SPEAKER_VOICE, 24000)
                ]
                return pcm16_to_float(b"".join(chunks)), 24000

            rendered = {}
            sentences = args.say or OTHER_SENTENCES[direction.source]
            for s in sentences:
                rendered[s] = await speak_async(s)
            speak = rendered.__getitem__
        parts, sr = [], 48000
        for s in sentences:
            a, sr = speak(s)
            parts += [a.astype(np.float32), np.zeros(int(sr * 1.5), np.float32)]
        audio = np.concatenate([np.zeros(sr // 2, np.float32), *parts])
        seconds = len(audio) / sr
        print(f"Speaking {len(sentences)} sentence(s), {seconds:.1f} s, {direction.describe()}")

        source = ArraySource(audio, sr)
        run_log = RunLog("offline", args)
        pipeline = Pipeline(
            direction,
            client,
            source,
            [sink],
            voice=args.voice,
            on_event=run_log.on_event,
            caption_stt=args.captions,
        )
        run_log.pipeline, run_log.client = pipeline, client
        task = asyncio.create_task(pipeline.run())
        while not source.finished and not pipeline.fatal:
            await asyncio.sleep(0.1)
        await asyncio.sleep(1.0)  # let the last pause be heard
        await pipeline.drain()
        pipeline.stop()
        await task
        print_summary(pipeline, client, run_log.write())

    out = sink.audio()
    if args.save:
        write_wav(Path(args.save), out, TTS_RATE)
        print(f"translation saved to {args.save} ({len(out) / TTS_RATE:.1f} s)")
    if args.play and out.size:
        from mozhi.audio.playback import play_clip

        print(f"playing the translation on {args.play}...")
        play_clip(headphones_name(args.play), out, TTS_RATE)


async def run_live(args, direction: Direction, key: str) -> None:
    from mozhi.audio.mic import MicCapture
    from mozhi.audio.playback import PlaybackStream

    mic_name = args.mic or os.environ.get("MOZHI_MIC", "")
    if not mic_name:
        sys.exit("Set MOZHI_MIC in .env or pass --mic")
    mic = MicCapture(mic_name)
    sinks = [PlaybackStream("CABLE Input", samplerate=TTS_RATE)]
    if args.monitor:
        sinks.append(PlaybackStream(headphones_name(args.monitor), samplerate=TTS_RATE))
    print(f"Mic: {mic.endpoint.name}. Output: CABLE Input (Meet's mic must be 'CABLE Output').")
    if args.monitor:
        print(f"Also playing on: {sinks[1].endpoint.name}")
    print(f"{direction.describe()}. Speak in {LANGUAGE_NAMES[direction.source]}; Ctrl+C to stop.")

    async with SarvamClient(key) as client:
        await client.warm_up()
        run_log = RunLog("live", args)
        pipeline = Pipeline(
            direction, client, RingSource(mic), sinks, voice=args.voice, on_event=run_log.on_event
        )
        run_log.pipeline, run_log.client = pipeline, client
        print(f"Log (updated after every turn): {run_log.path}")
        for s in sinks:
            s.start()
        mic.start()
        try:
            await pipeline.run()
        except asyncio.CancelledError:
            print("\nStopping (finishing the last turn, up to 3 s)...")
            raise
        finally:
            pipeline.stop()
            mic.stop()
            for s in sinks:
                s.stop()
            print_summary(pipeline, client, run_log.write())


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("mode", choices=["offline", "live"])
    p.add_argument("--from", dest="source", default="en", choices=["en", "ta", "hi"])
    p.add_argument("--to", dest="target", default="ta", choices=["en", "ta", "hi"])
    p.add_argument("--voice", help="Bulbul voice (default per language)")
    p.add_argument("--say", action="append", help="offline: sentence to speak (repeatable)")
    p.add_argument("--save", help="offline: write the translation to this wav file")
    p.add_argument(
        "--captions", action="store_true", help="also transcribe the source (translate mode)"
    )
    p.add_argument(
        "--play", help="offline: play the translation on headphones (bluetooth/usb/wired or a name)"
    )
    p.add_argument("--mic", help="live: microphone name (default MOZHI_MIC)")
    p.add_argument(
        "--monitor", help="live: also play on headphones (bluetooth/usb/wired or a name)"
    )
    args = p.parse_args()
    # Tamil and Hindi text must print on the Windows console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    load_env()
    setup_logging(ROOT / "logs", console=False)
    key = load_api_key()
    if not key:
        sys.exit("No Sarvam API key: set SARVAM_API_KEY in .env")
    direction = Direction(args.source, args.target)
    if direction.source == direction.target:
        sys.exit("--from and --to must differ")
    runner = run_offline if args.mode == "offline" else run_live
    try:
        asyncio.run(runner(args, direction, key))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
