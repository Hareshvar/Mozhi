"""Stand-in for the call app: plays a steady sine tone on an output device.

Launched by routing_tests.py *outside* Mozhi's process tree (like a real
Meet/Zoom/Teams process), so EXCLUDE-mode loopback should capture it.
"""

import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

p = argparse.ArgumentParser()
p.add_argument("--freq", type=float, default=440.0)
p.add_argument("--dbfs", type=float, default=-20.0, help="peak level")
p.add_argument("--seconds", type=float, default=60.0)
p.add_argument(
    "--device", default=None, help="output device name substring (default: system default)"
)
p.add_argument("--pidfile", required=True)
a = p.parse_args()

Path(a.pidfile).write_text(str(os.getpid()))
sr = 48000
amp = 10 ** (a.dbfs / 20)
phase = 0

dev = None
if a.device:
    api = next(i for i, h in enumerate(sd.query_hostapis()) if h["name"] == "Windows WASAPI")
    dev = next(
        i
        for i, d in enumerate(sd.query_devices())
        if d["hostapi"] == api
        and d["max_output_channels"] > 0
        and a.device.lower() in d["name"].lower()
    )


def cb(out, frames, t, status):
    global phase
    n = np.arange(frames) + phase
    s = (amp * np.sin(2 * np.pi * a.freq * n / sr)).astype(np.float32)
    out[:] = np.repeat(s[:, None], out.shape[1], axis=1)
    phase += frames


with sd.OutputStream(samplerate=sr, channels=2, dtype="float32", device=dev, callback=cb):
    end = time.time() + a.seconds
    while time.time() < end and Path(a.pidfile).exists():
        time.sleep(0.1)
sys.exit(0)
