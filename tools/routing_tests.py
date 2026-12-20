"""Pre-build audio routing tests for Mozhi (Windows).

A  Call speaker = laptop speakers, endpoint MUTED -> process loopback still gets full level?
B  (fallback) speaker volume = 0 instead of mute -> full level?
C  Mozhi's English plays in the headphones while laptop speakers stay muted (needs a human).
D  Mozhi's own output never appears in the EXCLUDE-mode loopback capture.
E  Wired-jack fallback: call app session ducked to 15% -> captured level drop -> matching gain.

A "call app" is simulated by tools/tone_source.py (440 Hz) launched outside
this process tree. Mozhi's own output is a 1 kHz tone (or a spoken line for C).

Usage:
  python tools/routing_tests.py                 # A, B, D, E (automatic)
  python tools/routing_tests.py --c "Headphones" # also C: plays a line on that device
  python tools/routing_tests.py --list           # list output devices
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import psutil
import sounddevice as sd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi.audio import devices as ep  # noqa: E402
from mozhi.audio.process_loopback import (  # noqa: E402
    PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE as EXCLUDE,
)
from mozhi.audio.process_loopback import (  # noqa: E402
    PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE as INCLUDE,
)
from mozhi.audio.process_loopback import ProcessLoopbackCapture  # noqa: E402

SR = 48000
SOURCE_FREQ, MOZHI_FREQ = 440.0, 1000.0
SOURCE_DBFS = -20.0  # peak; sine RMS = peak - 3.01 dB
MY_PID = os.getpid()


# ------------------------------------------------------------------ helpers
def capture(seconds: float, mode: int = EXCLUDE, pid: int = MY_PID) -> np.ndarray:
    blocks: list[np.ndarray] = []
    lock = threading.Lock()

    def on_audio(b):
        with lock:
            blocks.append(b)

    with ProcessLoopbackCapture(pid, mode, SR, 2, on_audio):
        time.sleep(0.4)  # settle
        with lock:
            blocks.clear()
        time.sleep(seconds)
    with lock:
        data = np.concatenate(blocks) if blocks else np.zeros((0, 2), np.int16)
    return data.astype(np.float32).mean(axis=1) / 32768.0


def rms_dbfs(x: np.ndarray) -> float:
    if x.size == 0:
        return float("-inf")
    r = float(np.sqrt(np.mean(x**2)))
    return 20 * np.log10(r) if r > 0 else float("-inf")


def band_dbfs(x: np.ndarray, f: float) -> float:
    """Level of one tone (dBFS RMS) via windowed FFT."""
    if x.size < SR // 4:
        return float("-inf")
    w = np.hanning(x.size)
    spec = np.abs(np.fft.rfft(x * w)) / (w.sum() / 2)
    freqs = np.fft.rfftfreq(x.size, 1 / SR)
    k = np.argmin(abs(freqs - f))
    peak = spec[max(k - 3, 0) : k + 4].max()
    return 20 * np.log10(peak / np.sqrt(2)) if peak > 0 else float("-inf")


def fmt(v: float) -> str:
    return "silent" if v == float("-inf") else f"{v:6.1f} dBFS"


def launch_call_app(seconds: float, device: str | None) -> int:
    """Start tone_source.py outside our process tree (via the shell) and return its PID."""
    tmp = Path(tempfile.mkdtemp(prefix="mozhi_"))
    pidfile = tmp / "source.pid"
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe") if py.with_name("pythonw.exe").exists() else py
    args = (
        f'"{pyw}" "{ROOT / "tools" / "tone_source.py"}" --freq {SOURCE_FREQ} --dbfs {SOURCE_DBFS} '
        f'--seconds {seconds} --pidfile "{pidfile}"'
    )
    if device:
        args += f' --device "{device}"'
    vbs = tmp / "launch.vbs"
    vbs.write_text(
        'CreateObject("WScript.Shell").Run "' + args.replace('"', '""') + '", 0, False\n'
    )
    subprocess.Popen(["explorer.exe", str(vbs)])
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            pid = int(pidfile.read_text())
            launch_call_app.pidfile = pidfile
            return pid
        time.sleep(0.1)
    raise RuntimeError("tone source did not start")


def in_my_tree(pid: int) -> bool:
    try:
        return any(p.pid == MY_PID for p in psutil.Process(pid).parents())
    except psutil.NoSuchProcess:
        return False


def play_tone_async(device_index: int, freq: float, seconds: float, dbfs: float = -20.0):
    t = np.arange(int(SR * seconds)) / SR
    s = (10 ** (dbfs / 20) * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sd.play(np.column_stack([s, s]), SR, device=device_index)


def sapi_line(text: str) -> tuple[np.ndarray, int]:
    import comtypes.client

    path = Path(tempfile.mkdtemp(prefix="mozhi_")) / "line.wav"
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    stream.Open(str(path), 3)
    voice.AudioOutputStream = stream
    voice.Speak(text)
    stream.Close()
    with wave.open(str(path)) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        if w.getnchannels() == 2:
            a = a.reshape(-1, 2).mean(axis=1)
    return a, sr


# ------------------------------------------------------------------ tests
def run(args) -> dict:
    speakers = ep.find_output(args.speaker) if args.speaker else ep.default_output()
    if not speakers or not speakers.endpoint_id:
        sys.exit(f"Speaker endpoint not found: {args.speaker}")
    headphones = ep.find_output(args.c) if args.c else None
    mozhi_out = headphones or speakers

    res: dict = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "windows_build": sys.getwindowsversion().build,
        "speaker_endpoint": speakers.name,
        "mozhi_output": mozhi_out.name,
        "source_peak_dbfs": SOURCE_DBFS,
        "expected_rms_dbfs": round(SOURCE_DBFS - 3.01, 2),
    }
    orig_mute, orig_vol = ep.get_mute(speakers.endpoint_id), ep.get_volume(speakers.endpoint_id)
    src_pid = None
    try:
        print(f"Speaker endpoint (call app output): {speakers.name}")
        print(f"Mozhi output: {mozhi_out.name}")
        src_pid = launch_call_app(90, speakers.name)
        res["call_app_pid"] = src_pid
        res["call_app_in_mozhi_tree"] = in_my_tree(src_pid)
        in_tree = res["call_app_in_mozhi_tree"]
        print(f"Simulated call app PID {src_pid} (inside Mozhi's tree: {in_tree})")
        time.sleep(1.0)

        # Baseline
        ep.set_mute(speakers.endpoint_id, False)
        base = rms_dbfs(capture(2.0))
        res["baseline_unmuted_dbfs"] = round(base, 2)
        print(f"\nBaseline (speakers unmuted, vol {orig_vol:.2f}): {fmt(base)}")

        # A: endpoint mute
        ep.set_mute(speakers.endpoint_id, True)
        time.sleep(0.3)
        a = rms_dbfs(capture(2.0))
        res["A_muted_dbfs"] = round(a, 2)
        res["A_pass"] = bool(a > -60 and abs(a - base) <= 1.0)
        print(f"A  endpoint muted:            {fmt(a)}  -> {'PASS' if res['A_pass'] else 'FAIL'}")

        # B: volume 0 instead of mute (run always, for the record)
        ep.set_mute(speakers.endpoint_id, False)
        ep.set_volume(speakers.endpoint_id, 0.0)
        time.sleep(0.3)
        b = rms_dbfs(capture(2.0))
        res["B_volume0_dbfs"] = round(b, 2)
        res["B_pass"] = bool(b > -60 and abs(b - base) <= 1.0)
        print(f"B  volume 0 (not muted):      {fmt(b)}  -> {'PASS' if res['B_pass'] else 'FAIL'}")
        ep.set_volume(speakers.endpoint_id, orig_vol)
        ep.set_mute(speakers.endpoint_id, True)

        # E: session duck fallback (wired-jack case)
        n = ep.set_session_volume(src_pid, 0.15)
        time.sleep(0.3)
        e = rms_dbfs(capture(2.0))
        ep.set_session_volume(src_pid, 1.0)
        res["E_sessions_ducked"] = n
        res["E_ducked_dbfs"] = round(e, 2)
        res["E_gain_to_restore_db"] = round(base - e, 2) if e > -90 else None
        print(
            f"E  session ducked to 15%:     {fmt(e)}  ({n} session(s); gain to restore "
            f"{res['E_gain_to_restore_db']} dB, theory {20 * np.log10(1 / 0.15):.1f} dB)"
        )

        # D: Mozhi's own 1 kHz output must be absent from EXCLUDE capture
        play_tone_async(mozhi_out.sd_index, MOZHI_FREQ, 6.0)
        time.sleep(0.5)
        x_ex = capture(2.0, EXCLUDE)
        x_in = capture(2.0, INCLUDE)  # positive control: only Mozhi's own audio
        sd.stop()
        res["D_exclude_1k_dbfs"] = round(band_dbfs(x_ex, MOZHI_FREQ), 2)
        res["D_exclude_440_dbfs"] = round(band_dbfs(x_ex, SOURCE_FREQ), 2)
        res["D_control_include_1k_dbfs"] = round(band_dbfs(x_in, MOZHI_FREQ), 2)
        res["D_control_include_440_dbfs"] = round(band_dbfs(x_in, SOURCE_FREQ), 2)
        res["D_pass"] = bool(
            res["D_control_include_1k_dbfs"] > -40
            and res["D_exclude_1k_dbfs"] < -80
            and res["D_exclude_440_dbfs"] > -40
        )
        print(
            f"D  EXCLUDE capture: 1 kHz (Mozhi) {fmt(res['D_exclude_1k_dbfs'])}, "
            f"440 Hz (call) {fmt(res['D_exclude_440_dbfs'])}"
        )
        print(
            f"   control INCLUDE: 1 kHz (Mozhi) {fmt(res['D_control_include_1k_dbfs'])}, "
            f"440 Hz (call) {fmt(res['D_control_include_440_dbfs'])}"
            f"  -> {'PASS' if res['D_pass'] else 'FAIL'}"
        )

        # C: headphones (human check)
        if headphones:
            res["C_same_endpoint_as_speakers"] = ep.same_endpoint(headphones, speakers)
            if res["C_same_endpoint_as_speakers"]:
                print(
                    "\nC  WARNING: headphones and laptop speakers are the same Windows endpoint "
                    "(wired jack). Muting would silence Mozhi too -> use the ducking fallback (E)."
                )
            else:
                line, lsr = sapi_line("This is Mozhi. You should hear me only in your headphones.")
                print(
                    f"\nC  Playing a spoken line on '{headphones.name}' "
                    f"(laptop speakers muted: {ep.get_mute(speakers.endpoint_id)}) ..."
                )
                sd.play(np.column_stack([line, line]), lsr, device=headphones.sd_index)
                sd.wait()
                res["C_played"] = True
                print("   Did you hear it in the headphones, and nothing from the laptop speakers?")
        else:
            res["C_played"] = False
            print('\nC  skipped (no headphones given; run with --c "<device name>")')
    finally:
        sd.stop()
        if src_pid and getattr(launch_call_app, "pidfile", None):
            launch_call_app.pidfile.unlink(missing_ok=True)  # tells the source to exit
            try:
                psutil.Process(src_pid).wait(3)
            except Exception:
                pass
        ep.set_volume(speakers.endpoint_id, orig_vol)
        ep.set_mute(speakers.endpoint_id, orig_mute)
    return res


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--speaker", help="laptop speaker device (name part); default = system default output"
    )
    p.add_argument(
        "--c", metavar="HEADPHONES", help="run test C on this headphone device (name part)"
    )
    p.add_argument("--list", action="store_true")
    args = p.parse_args()
    if args.list:
        for d in ep.list_outputs():
            print(f"{d.sd_index:3}  {d.name}")
        return
    res = run(args)
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    out = logs / f"routing_tests_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(res, indent=2))
    print(f"\nLog: {out}")


if __name__ == "__main__":
    main()
