"""Audio routing tests for Mozhi (Implementation.md Phase 1).

Modes
  check      Device report: VB-CABLE, speakers, headphones, mic, Bluetooth
             hands-free, same-endpoint, mute state, Windows defaults. Automatic.
  synthetic  A, B, D, wired fallback and "Listening to" against a stand-in call
             app (tools/tone_source.py, a 440 Hz tone on the laptop speakers).
             Automatic; you will hear a short beep from the laptop speakers.
  call       Guided test on a real Google Meet call (A, B if needed, C, D,
             wired fallback, outgoing path, "Listening to"). Needs you and a
             second device (phone) in the call.
  whatsapp   Guided WhatsApp Desktop check: own device settings, or the
             Windows-defaults setup (Architecture.md §3.6).

Device names come from .env (MOZHI_LAPTOP_SPEAKERS, MOZHI_MIC,
MOZHI_HEADPHONES_BLUETOOTH / _USB / _WIRED) unless given on the command line.
Each run writes a JSON log to logs/. Mute, volume, session volumes and
Windows default devices are always put back as they were.

Usage
  python tools/routing_tests.py check
  python tools/routing_tests.py synthetic
  python tools/routing_tests.py call
  python tools/routing_tests.py call --only D,C   # repeat some steps only
  python tools/routing_tests.py whatsapp
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi.audio import devices as dv  # noqa: E402
from mozhi.audio import sessions as ss  # noqa: E402
from mozhi.audio.levels import (  # noqa: E402
    SILENT,
    active_dbfs,
    apply_gain_db,
    fmt,
    rms_dbfs,
    tone_dbfs,
    tone_prominence_db,
)
from mozhi.audio.mic import MicCapture  # noqa: E402
from mozhi.audio.playback import PlaybackStream, play_clip  # noqa: E402
from mozhi.audio.process_loopback import (  # noqa: E402
    PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE as EXCLUDE,
)
from mozhi.audio.process_loopback import (  # noqa: E402
    PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE as INCLUDE,
)
from mozhi.audio.process_loopback import ProcessLoopbackCapture  # noqa: E402
from mozhi.audio.ringbuffer import RingBuffer  # noqa: E402
from mozhi.env import load_env  # noqa: E402

SR = 48000
MY_PID = os.getpid()

# Synthetic call app
SOURCE_FREQ = 440.0
SOURCE_DBFS = -20.0  # peak; sine RMS is 3.01 dB lower

# Mozhi's own test tones (D): different frequencies so each can be measured
CABLE_TONE = (1000.0, -20.0)  # into CABLE Input (goes to the other side)
HEADPHONE_TONE = (1300.0, -40.0)  # into the headphones (quiet: you may be wearing them)

ABSENT_DBFS = -75.0  # with nothing else playing, a tone below this is "not there"
STANDS_OUT_DB = 10.0  # under speech: a tone is "there" if it stands this far above its neighbours
PRESENT_DBFS = -50.0  # call audio louder than this is "clearly there"
DUCK = 0.15
DUCK_GAIN_DB = 20 * math.log10(1 / DUCK)  # +16.5 dB

LINE_HEADPHONES = "This is Mozhi. You should hear me only in your headphones."
LINE_OUTGOING = "Hello, this is Mozhi testing the call. One thousand two hundred units by Friday."


# ------------------------------------------------------------------ helpers
def say(text: str = "") -> None:
    print(text, flush=True)


def ask_yes(question: str) -> bool:
    while True:
        answer = input(f"{question} [y/n] ").strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


def pause(text: str = "Press Enter when ready...") -> None:
    input(text)


def capture(seconds: float, mode: int = EXCLUDE, pid: int = MY_PID) -> np.ndarray:
    """Process-loopback capture as mono float32 at 48 kHz."""
    ring = RingBuffer(int(SR * (seconds + 2)), channels=2)
    with ProcessLoopbackCapture(pid, mode, SR, 2, ring=ring):
        time.sleep(0.4)  # let the stream settle
        ring.clear()
        time.sleep(seconds)
        data = ring.read()
    return data.mean(axis=1) if len(data) else np.zeros(0, np.float32)


def sine(freq: float, dbfs: float, seconds: float, sr: int = SR) -> np.ndarray:
    t = np.arange(int(sr * seconds)) / sr
    return (10 ** (dbfs / 20) * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def speech(text: str) -> tuple[np.ndarray, int]:
    """English test line from the built-in Windows voice, rendered in memory (no file)."""
    import comtypes.client

    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    stream = comtypes.client.CreateObject("SAPI.SpMemoryStream")
    audio_format = comtypes.client.CreateObject("SAPI.SpAudioFormat")
    audio_format.Type = 34  # SAFT48kHz16BitMono
    stream.Format = audio_format
    voice.AudioOutputStream = stream
    voice.Speak(text)
    pcm = np.frombuffer(bytes(stream.GetData()), np.int16).astype(np.float32) / 32768
    return pcm, 48000


def r2(v: float) -> float | None:
    return None if v == SILENT or v is None else round(float(v), 2)


def verdict(ok: bool | None) -> str:
    return {True: "PASS", False: "FAIL", None: "CHECK"}[ok]


class Devices:
    """The devices under test, resolved from arguments or .env."""

    def __init__(self, args):
        env = load_env()
        get = lambda key, arg: (arg or os.environ.get(key) or env.get(key) or "").strip()  # noqa: E731
        self.endpoints = dv.list_endpoints()
        self.speakers_name = get("MOZHI_LAPTOP_SPEAKERS", getattr(args, "speakers", None))
        self.mic_name = get("MOZHI_MIC", getattr(args, "mic", None))
        self.headphone_names = {
            "bluetooth": get("MOZHI_HEADPHONES_BLUETOOTH", getattr(args, "bluetooth", None)),
            "usb": get("MOZHI_HEADPHONES_USB", getattr(args, "usb", None)),
            "wired": get("MOZHI_HEADPHONES_WIRED", getattr(args, "wired", None)),
        }
        self.refresh()

    def refresh(self) -> None:
        self.endpoints = dv.list_endpoints()
        R, C = dv.Flow.RENDER, dv.Flow.CAPTURE  # noqa: N806
        self.speakers = dv.match_endpoint(self.endpoints, self.speakers_name, R)
        self.mic = dv.match_endpoint(self.endpoints, self.mic_name, C)
        self.headphones = {
            kind: dv.match_endpoint(self.endpoints, name, R) if name else None
            for kind, name in self.headphone_names.items()
        }
        self.cable_in, self.cable_out = dv.find_cable(self.endpoints)

    def main_headphones(self) -> dv.Endpoint | None:
        for kind in ("bluetooth", "usb", "wired"):
            if self.headphones.get(kind):
                return self.headphones[kind]
        return None


class SpeakerState:
    """Remembers the speakers' mute and volume, and puts them back."""

    def __init__(self, endpoint: dv.Endpoint):
        self.id = endpoint.id
        self.mute = dv.get_mute(self.id)
        self.volume = dv.get_volume(self.id)

    def restore(self) -> None:
        dv.set_volume(self.id, self.volume)
        dv.set_mute(self.id, self.mute)


def write_log(mode: str, result: dict) -> Path:
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / f"routing_{mode}_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def header(result: dict, devs: Devices) -> None:
    result.update(
        {
            "time": datetime.now().isoformat(timespec="seconds"),
            "windows_build": sys.getwindowsversion().build,
            "speakers": devs.speakers.name if devs.speakers else None,
            "mic": devs.mic.name if devs.mic else None,
            "headphones": {k: (v.name if v else None) for k, v in devs.headphones.items()},
            "cable_input": devs.cable_in.name if devs.cable_in else None,
            "cable_output": devs.cable_out.name if devs.cable_out else None,
        }
    )


# ------------------------------------------------------------------ check
def run_check(args) -> dict:
    devs = Devices(args)
    result: dict = {"mode": "check"}
    header(result, devs)
    say("Output devices:")
    for e in devs.endpoints:
        if e.flow == dv.Flow.RENDER:
            say(f"   {e.name}   [{e.enumerator}]")
    say("Input devices:")
    for e in devs.endpoints:
        if e.flow == dv.Flow.CAPTURE:
            flag = "   <- Bluetooth hands-free" if dv.is_bluetooth_handsfree(e) else ""
            say(f"   {e.name}   [{e.enumerator}]{flag}")
    say()

    checks = []

    def item(name: str, ok: bool | None, detail: str = "") -> None:
        checks.append({"check": name, "result": verdict(ok), "detail": detail})
        say(f"{verdict(ok):5}  {name}{'  - ' + detail if detail else ''}")

    item("VB-CABLE 'CABLE Input' present", devs.cable_in is not None)
    item("VB-CABLE 'CABLE Output' present", devs.cable_out is not None)
    item(
        "Laptop speakers found",
        devs.speakers is not None,
        devs.speakers.name if devs.speakers else f"no match for {devs.speakers_name!r}",
    )
    if devs.speakers:
        muted = dv.get_mute(devs.speakers.id)
        item(
            "Laptop speakers muted",
            True if muted else None,
            "muted" if muted else "not muted (Mozhi will ask you to mute them during calls)",
        )
    item(
        "Microphone found",
        devs.mic is not None,
        devs.mic.name if devs.mic else f"no match for {devs.mic_name!r}",
    )
    if devs.mic:
        hf = dv.is_bluetooth_handsfree(devs.mic)
        item(
            "Microphone is not a Bluetooth hands-free mic",
            not hf,
            "Bluetooth hands-free: use the laptop's built-in mic instead" if hf else "",
        )
    for kind, name in devs.headphone_names.items():
        ep = devs.headphones.get(kind)
        if not name:
            item(f"Headphones ({kind})", None, "not set in .env")
        elif not ep:
            item(f"Headphones ({kind})", None, f"{name!r} not connected right now")
        else:
            same = devs.speakers is not None and dv.same_endpoint(ep, devs.speakers)
            item(
                f"Headphones ({kind}) separate from laptop speakers",
                not same,
                f"{ep.name}" + (" - SAME endpoint: wired fallback needed" if same else ""),
            )
    item(
        "Windows build supports process loopback (>= 19041)", sys.getwindowsversion().build >= 19041
    )
    names = {e.id: e.name for e in devs.endpoints}
    defaults = {
        "speaker": names.get(dv.get_default(dv.Flow.RENDER)),
        "speaker_communications": names.get(dv.get_default(dv.Flow.RENDER, dv.Role.COMMUNICATIONS)),
        "mic": names.get(dv.get_default(dv.Flow.CAPTURE)),
        "mic_communications": names.get(dv.get_default(dv.Flow.CAPTURE, dv.Role.COMMUNICATIONS)),
    }
    say("\nWindows defaults: " + ", ".join(f"{k} = {v}" for k, v in defaults.items()))
    result["checks"] = checks
    result["windows_defaults"] = defaults
    return result


# ------------------------------------------------------------------ synthetic
def launch_tone_source(seconds: float, device: str) -> tuple[int, Path]:
    """Start tone_source.py outside Mozhi's process tree (through the shell), like a call app."""
    tmp = Path(tempfile.mkdtemp(prefix="mozhi_"))
    pidfile = tmp / "source.pid"
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe") if py.with_name("pythonw.exe").exists() else py
    cmd = (
        f'"{pyw}" "{ROOT / "tools" / "tone_source.py"}" --freq {SOURCE_FREQ} '
        f'--dbfs {SOURCE_DBFS} --seconds {seconds} --pidfile "{pidfile}" --device "{device}"'
    )
    vbs = tmp / "launch.vbs"
    vbs.write_text('CreateObject("WScript.Shell").Run "' + cmd.replace('"', '""') + '", 0, False\n')
    subprocess.Popen(["explorer.exe", str(vbs)])
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            return int(pidfile.read_text()), pidfile
        time.sleep(0.1)
    raise RuntimeError("tone source did not start")


def stop_tone_source(pid: int, pidfile: Path) -> None:
    import psutil

    pidfile.unlink(missing_ok=True)  # the source exits when its pid file goes
    try:
        psutil.Process(pid).wait(3)
    except psutil.Error:
        pass
    for f in pidfile.parent.glob("*"):
        f.unlink(missing_ok=True)
    pidfile.parent.rmdir()


def run_synthetic(args) -> dict:
    import psutil

    devs = Devices(args)
    if not devs.speakers or not devs.cable_in:
        sys.exit("Laptop speakers or CABLE Input not found; run 'check' first.")
    result: dict = {"mode": "synthetic", "source_peak_dbfs": SOURCE_DBFS}
    header(result, devs)
    expected = SOURCE_DBFS - 3.01
    result["expected_rms_dbfs"] = round(expected, 2)
    headphones = devs.main_headphones()
    state = SpeakerState(devs.speakers)
    pid = pidfile = None
    ducked: dict = {}
    try:
        say(f"Stand-in call app: {SOURCE_FREQ:.0f} Hz tone on '{devs.speakers.name}'")
        pid, pidfile = launch_tone_source(120, devs.speakers.name)
        in_tree = any(p.pid == MY_PID for p in psutil.Process(pid).parents())
        result["source_in_mozhi_tree"] = in_tree
        time.sleep(1.0)

        # Baseline + Listening to
        dv.set_mute(devs.speakers.id, False)
        time.sleep(0.5)
        heard = ss.scan_listening_to()
        result["listening_to"] = heard
        result["listening_to_pass"] = bool(heard)
        base = rms_dbfs(capture(2.0))
        result["baseline_unmuted_dbfs"] = r2(base)
        say(f"\nBaseline, speakers unmuted:   {fmt(base)}  (expected {expected:.1f})")
        say(f"Listening to: {', '.join(heard) or '(nothing)'}  -> {verdict(bool(heard))}")

        # A
        dv.set_mute(devs.speakers.id, True)
        time.sleep(0.3)
        a = rms_dbfs(capture(2.0))
        result["A_muted_dbfs"] = r2(a)
        result["A_pass"] = bool(a > PRESENT_DBFS and abs(a - base) <= 1.0)
        say(f"A  speakers muted:           {fmt(a)}  -> {verdict(result['A_pass'])}")

        # B
        dv.set_mute(devs.speakers.id, False)
        dv.set_volume(devs.speakers.id, 0.0)
        time.sleep(0.3)
        b = rms_dbfs(capture(2.0))
        result["B_volume0_dbfs"] = r2(b)
        result["B_pass"] = bool(b > PRESENT_DBFS and abs(b - base) <= 1.0)
        say(f"B  volume 0, not muted:      {fmt(b)}  -> {verdict(result['B_pass'])}")
        dv.set_volume(devs.speakers.id, state.volume)
        dv.set_mute(devs.speakers.id, True)

        # Wired fallback: duck the app's session, then add gain
        ducked = ss.set_app_volume(psutil.Process(pid).name(), DUCK)
        result["wired_sessions_ducked"] = len(ducked)
        time.sleep(0.3)
        x = capture(2.0)
        e = rms_dbfs(x)
        restored = rms_dbfs(apply_gain_db(x, DUCK_GAIN_DB))
        ss.restore_app_volume(ducked)
        ducked = {}
        result["wired_ducked_dbfs"] = r2(e)
        result["wired_after_gain_dbfs"] = r2(restored)
        result["wired_restore_error_db"] = r2(restored - base) if restored != SILENT else None
        result["wired_pass"] = bool(restored != SILENT and abs(restored - base) <= 1.0)
        say(
            f"Wired fallback: ducked to {DUCK:.0%} -> {fmt(e)}; +{DUCK_GAIN_DB:.1f} dB -> "
            f"{fmt(restored)} (off by {restored - base:+.2f} dB) -> {verdict(result['wired_pass'])}"
        )

        # D: Mozhi's own playback never in the EXCLUDE capture
        cable_f, cable_db = CABLE_TONE
        hp_f, hp_db = HEADPHONE_TONE
        streams = [PlaybackStream(devs.cable_in.name)]
        if headphones:
            streams.append(PlaybackStream(headphones.name))
        for s in streams:
            s.start()
        try:
            streams[0].enqueue(sine(cable_f, cable_db, 8))
            if headphones:
                streams[1].enqueue(sine(hp_f, hp_db, 8))
            time.sleep(0.3)
            x_ex = capture(2.5, EXCLUDE)
            x_in = capture(2.5, INCLUDE)  # control: Mozhi's own tree only
        finally:
            for s in streams:
                s.stop()
        d = {
            "exclude_cable_tone": r2(tone_dbfs(x_ex, SR, cable_f)),
            "exclude_call_tone": r2(tone_dbfs(x_ex, SR, SOURCE_FREQ)),
            "control_cable_tone": r2(tone_dbfs(x_in, SR, cable_f)),
            "control_call_tone": r2(tone_dbfs(x_in, SR, SOURCE_FREQ)),
        }
        if headphones:
            d["exclude_headphone_tone"] = r2(tone_dbfs(x_ex, SR, hp_f))
            d["control_headphone_tone"] = r2(tone_dbfs(x_in, SR, hp_f))
        lvl = lambda v: SILENT if v is None else v  # noqa: E731
        d_pass = (
            lvl(d["control_cable_tone"]) > cable_db - 3.01 - 3
            and lvl(d["exclude_cable_tone"]) < ABSENT_DBFS
            and tone_prominence_db(x_ex, SR, cable_f) < STANDS_OUT_DB
            and lvl(d["exclude_call_tone"]) > PRESENT_DBFS
        )
        if headphones:
            d_pass = (
                d_pass
                and lvl(d["exclude_headphone_tone"]) < ABSENT_DBFS
                and tone_prominence_db(x_ex, SR, hp_f) < STANDS_OUT_DB
            )
        result["D"] = d
        result["D_pass"] = bool(d_pass)
        say(
            f"D  capture without Mozhi:   CABLE tone {fmt(lvl(d['exclude_cable_tone']))}, "
            + (f"headphone tone {fmt(lvl(d['exclude_headphone_tone']))}, " if headphones else "")
            + f"call tone {fmt(lvl(d['exclude_call_tone']))}"
        )
        say(
            f"   control (Mozhi only):    CABLE tone {fmt(lvl(d['control_cable_tone']))}, "
            + (f"headphone tone {fmt(lvl(d['control_headphone_tone']))}, " if headphones else "")
            + f"call tone {fmt(lvl(d['control_call_tone']))}  -> {verdict(result['D_pass'])}"
        )
    finally:
        if ducked:
            ss.restore_app_volume(ducked)
        if pid:
            stop_tone_source(pid, pidfile)
        state.restore()
    return result


# ------------------------------------------------------------------ call
def call_app_sessions(devs: Devices) -> list[dict]:
    found = []
    for s in ss.list_sessions():
        app = ss.call_app_of(s)
        if app:
            found.append({"app": app, "process": s.process, "pid": s.pid, "endpoint": s.endpoint})
    return found


def measure_talk(seconds: float, prompt: str) -> tuple[float, np.ndarray]:
    pause(f"{prompt}\n   Press Enter, then talk into the phone for {seconds:.0f} seconds...")
    say("   Recording...")
    x = capture(seconds)
    level = active_dbfs(x, SR)
    say(f"   Call audio level: {fmt(level)}")
    return level, x


def capture_with_meter(seconds: float, app: str) -> tuple[np.ndarray, dict[str, float]]:
    """Loopback capture while also reading the app's own session meters (Windows'
    per-app volume meter), so a silent capture can be told apart from a silent app.
    Returns (mono audio, {endpoint name: loudest session peak in dBFS}).
    """
    ring = RingBuffer(int(SR * (seconds + 2)), channels=2)
    peaks: dict[str, float] = {}
    with ProcessLoopbackCapture(MY_PID, EXCLUDE, SR, 2, ring=ring):
        time.sleep(0.4)
        ring.clear()
        end = time.time() + seconds
        while time.time() < end:
            for sess in ss.list_sessions():
                if ss.call_app_of(sess) == app:
                    peaks[sess.endpoint] = max(peaks.get(sess.endpoint, 0.0), sess.peak)
            time.sleep(0.1)
        data = ring.read()
    x = data.mean(axis=1) if len(data) else np.zeros(0, np.float32)
    return x, {k: r2(20 * math.log10(v)) if v > 0 else None for k, v in peaks.items()}


def test_headphones(devs: Devices, kind: str, result: dict) -> None:
    name = devs.headphone_names.get(kind)
    key = f"C_{kind}"
    if not name:
        result[key] = {"result": "SKIPPED", "detail": "not set in .env"}
        return
    devs.refresh()
    ep = devs.headphones.get(kind)
    while ep is None:
        say(f"\nC ({kind}): '{name}' is not connected.")
        if not ask_yes(f"   Connect the {kind} headphones now and try again? (n = skip)"):
            result[key] = {"result": "SKIPPED", "detail": "not connected"}
            return
        time.sleep(2)
        devs.refresh()
        ep = devs.headphones.get(kind)
    same = dv.same_endpoint(ep, devs.speakers)
    entry: dict = {"device": ep.name, "same_endpoint_as_speakers": same}
    if same:
        say(f"\nC ({kind}): '{ep.name}' IS the laptop-speaker endpoint -> wired fallback applies.")
        entry["result"] = "FALLBACK"
        result[key] = entry
        return
    dv.set_mute(devs.speakers.id, True)
    say(f"\nC ({kind}): playing an English line on '{ep.name}' (laptop speakers muted).")
    if kind == "bluetooth":
        say(
            "   Tip: Bluetooth earbuds can switch to your phone while it is in a call\n"
            "   (AirPods with an iPhone do). Check they are connected to the LAPTOP:\n"
            "   Windows Settings > Bluetooth & devices should show them 'Connected'."
        )
    pause("   Put the headphones on, then press Enter...")
    audio, sr = speech(LINE_HEADPHONES)
    plays = 0
    while True:
        play_clip(ep.name, audio * 0.5, sr)
        plays += 1
        in_hp = ask_yes("   Did you hear it in the headphones?")
        if in_hp or plays >= 3 or not ask_yes("   Play it again?"):
            break
    from_spk = ask_yes("   Did any sound come from the laptop speakers?")
    entry.update(
        plays=plays,
        heard_in_headphones=in_hp,
        heard_from_speakers=from_spk,
        result=verdict(in_hp and not from_spk),
    )
    say(f"   -> {entry['result']}")
    result[key] = entry


def run_call(args) -> dict:
    devs = Devices(args)
    if not (devs.speakers and devs.cable_in and devs.cable_out):
        sys.exit("Laptop speakers or VB-CABLE not found; run 'check' first.")
    result: dict = {"mode": "call"}
    header(result, devs)
    state = SpeakerState(devs.speakers)
    ducked: dict = {}

    say(
        f"""
Real-call routing test
======================
1. On this laptop, join a Google Meet call in Chrome.
2. In Meet: Settings > Audio
     Microphone = CABLE Output (VB-Audio Virtual Cable)
     Speakers   = {devs.speakers.name}
3. Join the same call from your phone, with the phone's mic on.
   (You can be both sides: talk into the phone when asked.)
4. Keep the phone a little away from the laptop.
"""
    )
    pause("Press Enter when both are in the call...")
    only = {x.strip().upper() for x in (args.only or "").split(",") if x.strip()}
    want = lambda step: not only or step in only  # noqa: E731
    result["steps"] = sorted(only) or "all"
    try:
        apps = call_app_sessions(devs)
        result["call_app_sessions"] = apps
        on_speakers = [a for a in apps if a["endpoint"] == devs.speakers.name]
        say(
            "Call app audio found on: "
            + (", ".join(f"{a['app']} -> {a['endpoint']}" for a in apps) or "nothing yet")
        )
        if not on_speakers:
            say(
                "   Warning: no call-app audio on the laptop speakers yet. Check Meet's speaker\n"
                "   setting; the test continues."
            )

        if want("A"):
            # A
            say("\nTest A: laptop speakers muted, does Mozhi still get the call audio?")
            dv.set_mute(devs.speakers.id, False)
            unmuted, _ = measure_talk(
                8, "   First, speakers UNMUTED (you'll hear the phone from the laptop)."
            )
            dv.set_mute(devs.speakers.id, True)
            muted, _ = measure_talk(8, "   Now speakers MUTED.")
            heard_room = ask_yes(
                "   While muted, did you hear the phone's voice from the laptop speakers?"
            )
            a_pass = muted > PRESENT_DBFS and abs(muted - unmuted) <= 6.0 and not heard_room
            result["A"] = {
                "unmuted_active_dbfs": r2(unmuted),
                "muted_active_dbfs": r2(muted),
                "heard_from_speakers_while_muted": heard_room,
                "result": verdict(a_pass),
            }
            say(f"   A -> {verdict(a_pass)}")

            # B, only if A failed
            if not a_pass:
                say("\nTest B: volume 0 instead of mute.")
                dv.set_mute(devs.speakers.id, False)
                dv.set_volume(devs.speakers.id, 0.0)
                vol0, _ = measure_talk(8, "   Speakers at volume 0.")
                heard_room = ask_yes("   Did you hear the phone's voice from the laptop speakers?")
                b_pass = vol0 > PRESENT_DBFS and not heard_room
                result["B"] = {"volume0_active_dbfs": r2(vol0), "result": verdict(b_pass)}
                say(f"   B -> {verdict(b_pass)}")
                dv.set_volume(devs.speakers.id, state.volume)
                dv.set_mute(devs.speakers.id, True)

        if want("D"):
            # D
            say("\nTest D: Mozhi's own playback must never be in its capture.")
            dv.set_mute(devs.speakers.id, True)
            headphones = devs.main_headphones()
            cable_f, cable_db = CABLE_TONE
            hp_f, hp_db = HEADPHONE_TONE
            say(
                f"   Mozhi will play a {cable_f:.0f} Hz tone into the call (the phone will beep)"
                + (f" and a quiet {hp_f:.0f} Hz tone in '{headphones.name}'" if headphones else "")
                + "."
            )
            pause("   Press Enter, then talk into the phone for 8 seconds...")
            streams = [PlaybackStream(devs.cable_in.name)]
            if headphones:
                streams.append(PlaybackStream(headphones.name))
            for s in streams:
                s.start()
            try:
                streams[0].enqueue(sine(cable_f, cable_db, 10))
                if headphones:
                    streams[1].enqueue(sine(hp_f, hp_db, 10))
                time.sleep(0.5)
                say("   Recording...")
                x = capture(8)
            finally:
                for s in streams:
                    s.stop()
            call_level = active_dbfs(x, SR)
            cable_out = tone_prominence_db(x, SR, cable_f)
            d = {
                "call_active_dbfs": r2(call_level),
                "cable_tone_band_dbfs": r2(tone_dbfs(x, SR, cable_f)),
                "cable_tone_stands_out_db": r2(cable_out),
                "rule": f"a tone is present if it stands out >= {STANDS_OUT_DB:.0f} dB "
                "above neighbouring frequencies (speech alone: about -3 to +4 dB)",
            }
            hp_out = 0.0
            if headphones:
                hp_out = tone_prominence_db(x, SR, hp_f)
                d["headphone_tone_band_dbfs"] = r2(tone_dbfs(x, SR, hp_f))
                d["headphone_tone_stands_out_db"] = r2(hp_out)
            hp_ok = hp_out < STANDS_OUT_DB
            cable_ok = cable_out < STANDS_OUT_DB
            # The CABLE tone goes to the phone; if the phone plays it on its speaker
            # it can come back through the call (far-end echo), which is not a leak.
            d["cable_tone_note"] = (
                "absent" if cable_ok else "present: far-end echo from the phone, or a leak"
            )
            if call_level <= PRESENT_DBFS:
                d["result"] = "RETRY"
                say("   No voice heard from the call: talk into the phone during the 8 seconds.")
            elif cable_ok:
                d["result"] = verdict(hp_ok)
            else:
                d["result"] = verdict(None if hp_ok else False)
            result["D"] = d
            say(
                f"   Call audio {fmt(call_level)}; CABLE tone stands out {cable_out:+.1f} dB"
                + (f", headphone tone {hp_out:+.1f} dB" if headphones else "")
                + f" (present if >= {STANDS_OUT_DB:.0f} dB)  -> {d['result']}"
            )

        if want("C"):
            # C
            say("\nTest C: the translation plays only in the headphones.")
            for kind in ("bluetooth", "usb", "wired"):
                test_headphones(devs, kind, result)

        if want("WIRED"):
            # Wired fallback with the real call app (speech, so +-3 dB)
            say("\nWired fallback with the real call app: duck Chrome to 15% and add +16.5 dB.")
            dv.set_mute(devs.speakers.id, True)
            before, _ = measure_talk(8, "   Normal level first.")
            ducked = ss.set_app_volume("chrome", DUCK)
            after, xd = measure_talk(8, "   Now with Chrome ducked to 15%.")
            ss.restore_app_volume(ducked)
            ducked = {}
            boosted = active_dbfs(apply_gain_db(xd, DUCK_GAIN_DB), SR)
            w_pass = boosted != SILENT and abs(boosted - before) <= 3.0
            result["wired_fallback_call"] = {
                "normal_active_dbfs": r2(before),
                "ducked_active_dbfs": r2(after),
                "after_gain_active_dbfs": r2(boosted),
                "result": "INFO",
                "within_3db": w_pass,
                "note": "speech varies between takes; the +-1 dB check is the synthetic test",
            }
            say(
                f"   normal {fmt(before)}, ducked {fmt(after)}, "
                f"+gain {fmt(boosted)} (information only; exact check is in 'synthetic')"
            )

        if want("OUT"):
            # Outgoing path
            say(
                "\nOutgoing path: Mozhi plays a sentence into CABLE Input; "
                "the phone should hear it."
            )
            audio, sr = speech(LINE_OUTGOING)
            pause("   Hold the phone to your ear, then press Enter...")
            with MicCapture(devs.cable_out.name) as loop:
                time.sleep(0.2)
                loop.ring.clear()
                play_clip(devs.cable_in.name, audio * 0.7, sr)
                time.sleep(0.3)
                looped = loop.ring.read()
            level = active_dbfs(looped, loop.samplerate)
            clear = ask_yes("   Did the phone play the sentence clearly?")
            o_pass = clear and level > -40
            result["outgoing"] = {
                "cable_output_active_dbfs": r2(level),
                "heard_clearly_on_phone": clear,
                "result": verdict(o_pass),
            }
            say(f"   CABLE Output level {fmt(level)} -> {verdict(o_pass)}")

        if want("LISTEN"):
            # Listening to
            say("\n'Listening to' check: Mozhi should name a non-call app that makes sound.")
            if ask_yes(
                "   Start music in Spotify, Media Player or another app "
                "(not a Chrome/Edge tab). Ready?"
            ):
                seen: list[str] = []
                for _ in range(5):
                    for name in ss.scan_listening_to():
                        if name not in seen:
                            seen.append(name)
                    time.sleep(1)
                say(f"   Listening to: {', '.join(seen) or '(nothing)'}")
                right = bool(seen) and ask_yes("   Is that the app you started?")
                result["listening_to"] = {"seen": seen, "result": verdict(right)}
                say("   You can stop the music now.")
            else:
                result["listening_to"] = {"result": "SKIPPED"}
    finally:
        if ducked:
            ss.restore_app_volume(ducked)
        state.restore()
    return result


# ------------------------------------------------------------------ whatsapp
def run_whatsapp(args) -> dict:
    devs = Devices(args)
    if not (devs.speakers and devs.cable_in and devs.cable_out):
        sys.exit("Laptop speakers or VB-CABLE not found; run 'check' first.")
    result: dict = {"mode": "whatsapp"}
    header(result, devs)
    state = SpeakerState(devs.speakers)
    saved_defaults: dict = {}
    headphones = devs.main_headphones()

    say(
        """
WhatsApp Desktop check
======================
1. Start a WhatsApp voice call from this laptop to your phone, and answer it.
2. In the call window on the laptop, look for audio settings
   (the '...' menu, or a microphone/speaker picker).
"""
    )
    pause("Press Enter when the call is connected...")
    try:
        own = ask_yes("Does WhatsApp let you choose the Microphone AND the Speaker?")
        result["has_own_device_settings"] = own
        if own:
            result["setup"] = "app settings"
            say(
                "\nIn WhatsApp choose:\n"
                "   Microphone = CABLE Output (VB-Audio Virtual Cable)\n"
                f"   Speaker    = {devs.speakers.name}"
            )
            pause("Press Enter when set...")
        else:
            result["setup"] = "windows defaults"
            say("\nMozhi will set the Windows defaults (put back at the end):")
            say(f"   default mic     = {devs.cable_out.name}")
            say(f"   default speaker = {devs.speakers.name} (muted)")
            for flow in (dv.Flow.RENDER, dv.Flow.CAPTURE):
                for role in (dv.Role.CONSOLE, dv.Role.COMMUNICATIONS):
                    saved_defaults[(flow, role)] = dv.get_default(flow, role)
            dv.set_default(devs.cable_out.id)
            dv.set_default(devs.speakers.id)
            say("End the WhatsApp call and start a new one so it picks up the new defaults.")
            pause("Press Enter when the new call is connected...")

        apps = call_app_sessions(devs)
        result["call_app_sessions"] = apps
        say(
            "Call app audio found on: "
            + (", ".join(f"{a['app']} -> {a['endpoint']}" for a in apps) or "nothing")
        )

        dv.set_mute(devs.speakers.id, True)
        attempts = []
        for attempt in range(1, 4):
            pause(
                "\nIncoming: speakers muted.\n"
                "   Press Enter, then the person on the phone talks for 8 seconds..."
            )
            say("   Recording...")
            x, meters = capture_with_meter(8, "WhatsApp")
            level = active_dbfs(x, SR)
            meter_db = max((v for v in meters.values() if v is not None), default=None)
            say(f"   Mozhi's capture: {fmt(level)}")
            say(
                "   WhatsApp's own meter: "
                + (
                    ", ".join(
                        f"{k}: {fmt(v) if v is not None else 'silent'}" for k, v in meters.items()
                    )
                    or "no WhatsApp audio session"
                )
            )
            attempts.append({"capture_active_dbfs": r2(level), "whatsapp_meter_peak_dbfs": meters})
            if level > PRESENT_DBFS:
                break
            if meter_db is not None and meter_db > PRESENT_DBFS:
                say("   WhatsApp was making sound but Mozhi's capture was silent: a real problem.")
                break
            say("   Both silent: nobody seemed to be talking on the phone.")
            if attempt == 3 or not ask_yes("   Try again?"):
                break
        heard_room = ask_yes("   Did you hear the phone's voice from the laptop speakers?")
        in_pass = level > PRESENT_DBFS and not heard_room
        if level <= PRESENT_DBFS and (meter_db is None or meter_db <= PRESENT_DBFS):
            diagnosis = "no sound from WhatsApp (nobody talking?)"
        elif level <= PRESENT_DBFS:
            diagnosis = "WhatsApp made sound but the capture missed it"
        else:
            diagnosis = "captured"
        result["incoming"] = {
            "attempts": attempts,
            "heard_from_speakers_while_muted": heard_room,
            "diagnosis": diagnosis,
            "result": verdict(in_pass),
        }
        say(f"   -> {verdict(in_pass)} ({diagnosis})")

        if headphones:
            audio, sr = speech(LINE_HEADPHONES)
            pause(f"\nMozhi -> headphones ('{headphones.name}'). Put them on, press Enter...")
            play_clip(headphones.name, audio * 0.5, sr)
            hp = ask_yes("   Heard it in the headphones (and not from the speakers)?")
            result["headphone_check"] = {"device": headphones.name, "result": verdict(hp)}

        audio, sr = speech(LINE_OUTGOING)
        pause("\nOutgoing: hold the phone to your ear, press Enter...")
        play_clip(devs.cable_in.name, audio * 0.7, sr)
        out_ok = ask_yes("   Did the phone play the sentence clearly?")
        result["outgoing"] = {"result": verdict(out_ok)}

        works = (
            in_pass and out_ok and result.get("headphone_check", {}).get("result", "PASS") == "PASS"
        )
        result["result"] = verdict(works)
        say(f"\nWhatsApp ({result['setup']}): {verdict(works)}")
    finally:
        for (flow, role), endpoint_id in saved_defaults.items():
            if endpoint_id:
                try:
                    dv.set_default(endpoint_id, (role,))
                except OSError as exc:
                    say(f"Could not restore default {flow.value}/{role.name}: {exc}")
        if saved_defaults:
            say("Windows default devices put back.")
        state.restore()
    return result


# ------------------------------------------------------------------ main
def main() -> None:
    parser = argparse.ArgumentParser(description="Mozhi audio routing tests")
    parser.add_argument("mode", choices=["check", "synthetic", "call", "whatsapp"])
    parser.add_argument("--speakers", help="laptop speakers (name part); default from .env")
    parser.add_argument("--mic", help="microphone (name part)")
    parser.add_argument("--bluetooth", help="Bluetooth headphones (name part)")
    parser.add_argument("--usb", help="USB headphones (name part)")
    parser.add_argument("--wired", help="wired headphones (name part)")
    parser.add_argument(
        "--only",
        help="call mode: run only these steps, comma-separated: A,D,C,WIRED,OUT,LISTEN",
    )
    args = parser.parse_args()
    runner = {
        "check": run_check,
        "synthetic": run_synthetic,
        "call": run_call,
        "whatsapp": run_whatsapp,
    }[args.mode]
    try:
        result = runner(args)
    except KeyboardInterrupt:
        say("\nStopped. Devices were put back as they were.")
        return
    say(f"\nLog: {write_log(args.mode, result)}")


if __name__ == "__main__":
    main()
