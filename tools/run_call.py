"""Run a full two-way call from the terminal (Phase 3 debug view).

    python tools/run_call.py --you en --them ta --headphones bluetooth

Before starting, in Google Meet: microphone = "CABLE Output", speaker = the
laptop speakers, and mute the laptop speakers in Windows (not in Meet).

Captions for both sides print as the call goes. Ctrl+C ends the call. The
transcript and metrics are saved under %APPDATA%\\Mozhi\\calls\\<date_time>\\.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi.engine.routing import LANGUAGE_NAMES  # noqa: E402
from mozhi.engine.session import CallConfig, CallSession, describe  # noqa: E402
from mozhi.env import load_env  # noqa: E402
from mozhi.logging_setup import setup_logging  # noqa: E402
from mozhi.sarvam.client import SarvamClient  # noqa: E402
from mozhi.secrets import load_api_key  # noqa: E402

HEADPHONE_VARS = {
    "bluetooth": "MOZHI_HEADPHONES_BLUETOOTH",
    "usb": "MOZHI_HEADPHONES_USB",
    "wired": "MOZHI_HEADPHONES_WIRED",
}


def device_name(choice: str) -> str:
    var = HEADPHONE_VARS.get(choice)
    name = os.environ.get(var, "") if var else choice
    if not name:
        sys.exit(f"No headphones set for {choice!r} in .env")
    return name


class Captions:
    def __init__(self, cfg: CallConfig):
        self.cfg = cfg

    def who(self, side: str) -> tuple[str, str, str]:
        if side == "you":
            return "You ", self.cfg.you_speak, self.cfg.they_speak
        return "Them", self.cfg.they_speak, self.cfg.you_speak

    def __call__(self, side: str, kind: str, d: dict) -> None:
        now = time.strftime("%H:%M:%S")
        if side == "call":
            if kind == "warning":
                print(f"\n!! {d['text']}")
            elif kind == "warning_cleared":
                print(f"\n(ok again: {d['id']})")
            elif kind == "status":
                print(f"[{now}] status: {d['status']}")
            elif kind == "echo":
                print(f"[{now}] echo gate {'ON' if d['active'] else 'off'} (score {d['score']})")
            elif kind == "listening_to" and d.get("apps"):
                print(f"[{now}] also hearing: {', '.join(d['apps'])}")
            elif kind == "started":
                print(
                    f"\nCall started{' (wired fallback on)' if d['wired'] else ''}. Ctrl+C ends it."
                )
            elif kind == "ended":
                if d.get("fatal"):
                    print(f"\nSTOPPED: {d['fatal']}")
            return
        name, src, tgt = self.who(side)
        if kind == "speech_start":
            print(f"[{now}] {name} speaking...")
        elif kind == "text":
            print(f"[{now}] {name} ({LANGUAGE_NAMES[src]}): {d['source'] or '...'}")
            print(f"{'':11}-> {LANGUAGE_NAMES[tgt]}: {d['target']}")
        elif kind == "source_text":
            print(f"{'':11}({LANGUAGE_NAMES[src]}, full): {d['source']}")
        elif kind == "dropped":
            print(f"{'':11}(not played: {d['reason']}: {d['text']})")
        elif kind == "missed":
            print(f"{'':11}[missed speech]: too far behind, turn {d['turn']} skipped")
        elif kind == "catching_up":
            print(f"{'':11}{'Catching up...' if d['active'] else 'Caught up.'}")
        elif kind == "turn_failed":
            print(f"{'':11}FAILED: {d['error']}")
        elif kind == "turn_done" and d.get("delay_ms") is not None:
            print(
                f"{'':11}voice in {d['delay_ms'] / 1000:.1f} s "
                f"(STT {d['stt_ms']}, translate {d['translate_ms']}, "
                f"TTS {d['tts_first_byte_ms']}, waited {d['to_playback_ms']} ms)"
            )


def print_summary(session: CallSession) -> None:
    m = session.metrics()
    print("\n--- call summary ---")
    for key, label in (("outgoing", "You -> them"), ("incoming", "Them -> you")):
        s = m[key].get("summary", {})
        if s.get("voiced_turns"):
            print(
                f"{label}: {s['voiced_turns']} turns, median {s['delay_median_ms'] / 1000:.2f} s, "
                f"90th pct {s['delay_p90_ms'] / 1000:.2f} s, within 3 s {s['within_3s']}/"
                f"{s['voiced_turns']}, failed {s['failed']}"
            )
        else:
            print(f"{label}: no turns spoken")
    inc = m["incoming"]
    print(
        f"Echo: incoming paused {m['incoming_gated_s']} s while your translation played; "
        f"{inc.get('dropped_echo', 0)} echo turn(s) dropped; {inc.get('missed', 0)} missed."
    )
    u = m["usage"]
    print(
        f"Used: {u['stt_seconds']} s of speech-to-text, {u['translate_chars']} chars translated, "
        f"{u['tts_chars']} chars spoken, about Rs {u['cost_inr']}"
    )
    if session.record:
        print(f"Transcript and metrics: {session.record.dir}")


async def run(cfg: CallConfig, key: str) -> None:
    async with SarvamClient(key) as client:
        await client.warm_up()
        session = CallSession(cfg, client, on_event=Captions(cfg))
        try:
            await session.run()
        except asyncio.CancelledError:
            print("\nEnding the call...")
            raise
        finally:
            print_summary(session)


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--you", default="en", choices=["en", "ta", "hi"], help="language you speak")
    p.add_argument("--them", default="ta", choices=["en", "ta", "hi"], help="language they speak")
    p.add_argument("--headphones", default="bluetooth", help="bluetooth/usb/wired or a name")
    p.add_argument("--mic", help="microphone name (default MOZHI_MIC)")
    p.add_argument("--speakers", help="laptop speakers name (default MOZHI_LAPTOP_SPEAKERS)")
    p.add_argument("--voice-you", help="voice for your translated words (their language)")
    p.add_argument("--voice-them", help="voice for their translated words (your language)")
    p.add_argument("--no-captions", action="store_true", help="skip the extra caption STT")
    p.add_argument("--no-echo-check", action="store_true", help="turn off the echo text check")
    p.add_argument(
        "--echo-gate",
        default="auto",
        choices=["auto", "always", "never"],
        help="echo gate: auto (on only when echo is found), always (Phase 3), never",
    )
    p.add_argument("--no-tone", action="store_true", help="no 'Translating…' tone into the call")
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    load_env()
    setup_logging(ROOT / "logs", console=False)
    key = load_api_key()
    if not key:
        sys.exit("No Sarvam API key: set SARVAM_API_KEY in .env")
    if args.you == args.them:
        sys.exit("--you and --them must differ")
    cfg = CallConfig(
        you_speak=args.you,
        they_speak=args.them,
        mic=args.mic or os.environ.get("MOZHI_MIC", ""),
        headphones=device_name(args.headphones),
        laptop_speakers=args.speakers or os.environ.get("MOZHI_LAPTOP_SPEAKERS", ""),
        voices={args.them: args.voice_you, args.you: args.voice_them},
        caption_stt=not args.no_captions,
        echo_text_check=not args.no_echo_check,
        echo_gate=args.echo_gate,
        translating_tone=not args.no_tone,
    )
    if not cfg.mic:
        sys.exit("Set MOZHI_MIC in .env or pass --mic")
    print(describe(cfg))
    print(f"Mic: {cfg.mic} | Headphones: {cfg.headphones} | Speakers: {cfg.laptop_speakers}")
    try:
        asyncio.run(run(cfg, key))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
