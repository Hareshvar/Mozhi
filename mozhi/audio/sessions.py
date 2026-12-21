"""Audio sessions: which apps are making sound, and per-app volume.

Two uses (Architecture.md §3.3, §3.4):
- "Listening to": exclude-mode loopback captures every app except Mozhi, so
  during a call Mozhi lists any non-call app that is producing sound.
- Wired-jack fallback: turn the call app's session volume down, then restore it.

Sessions are read from **every** active render endpoint, not only the
default one: the call app plays to the laptop speakers while the Windows
default may be the headphones.

Call apps are recognised by their own process name or any parent's, because
WhatsApp and Teams play audio from child `msedgewebview2` processes.
"""

from __future__ import annotations

import os
import warnings
from dataclasses import dataclass, field

warnings.filterwarnings("ignore", message="COMError attempting to get property", module="pycaw")

# Process names (lower case, without .exe) of supported call apps.
CALL_APPS = {
    "chrome": "Chrome",
    "msedge": "Edge",
    "firefox": "Firefox",
    "zoom": "Zoom",
    "ms-teams": "Teams",
    "teams": "Teams",
    "whatsapp": "WhatsApp",
    "whatsapp.root": "WhatsApp",
}

# Below this session peak an app counts as silent (about -50 dBFS).
SOUND_THRESHOLD = 0.003

SYSTEM_SOUNDS = "Windows sounds"


@dataclass
class SessionInfo:
    pid: int
    process: str  # lower-case process name without .exe ("" for system sounds)
    ancestors: list[str] = field(default_factory=list)  # parent names, nearest first
    endpoint: str = ""  # friendly name of the endpoint the session plays to
    peak: float = 0.0  # current peak, 0.0–1.0 (IAudioMeterInformation)
    volume: float = 1.0  # session volume, 0.0–1.0 (ISimpleAudioVolume)
    display_name: str = ""


# ----------------------------------------------------------------- pure logic
def _clean(name: str) -> str:
    name = name.lower()
    return name[:-4] if name.endswith(".exe") else name


def call_app_of(session: SessionInfo) -> str | None:
    """Friendly call-app name if the session belongs to one (directly or via a parent)."""
    for name in [session.process, *session.ancestors]:
        app = CALL_APPS.get(_clean(name))
        if app:
            return app
    return None


def app_label(session: SessionInfo) -> str:
    """Name to show the host, e.g. "Spotify", "Windows sounds"."""
    if session.pid == 0:
        return SYSTEM_SOUNDS
    call = call_app_of(session)
    if call:
        return call
    if session.display_name and not session.display_name.startswith("@"):
        return session.display_name
    base = _clean(session.process) or f"PID {session.pid}"
    return base[:1].upper() + base[1:]


def listening_to(
    sessions: list[SessionInfo],
    own_pids: set[int] | None = None,
    threshold: float = SOUND_THRESHOLD,
) -> list[str]:
    """Names of non-call apps currently making sound (Mozhi's own processes excluded)."""
    own_pids = own_pids or set()
    names: list[str] = []
    for s in sessions:
        if s.pid in own_pids or s.peak < threshold or call_app_of(s):
            continue
        label = app_label(s)
        if label not in names:
            names.append(label)
    return names


@dataclass
class CallAppAudio:
    """One audio session of a call app: which device it records from or plays to."""

    app: str  # "Chrome", "Zoom", ...
    flow: str  # "capture" or "render"
    endpoint: str  # friendly name of the device
    active: bool  # the session is running right now (not just opened earlier)


def call_app_problems(
    sessions: list[CallAppAudio],
    cable_output: str = "CABLE Output",
    cable_input: str = "CABLE Input",
    headphones: str | None = None,
) -> list[tuple[str, str]]:
    """Wrong call-app devices, from its audio sessions (Architecture.md §8).

    Returns (warning id, text) pairs. Only active sessions count: a browser
    may keep an old session open on a device it no longer uses. `headphones`
    is Mozhi's output; pass None with wired headphones (they share the
    speakers' endpoint, so the call app playing there is correct).
    """
    from mozhi.audio.devices import normalize_name

    def same(a: str, b: str) -> bool:
        return normalize_name(b) in normalize_name(a)

    problems: list[tuple[str, str]] = []
    seen: set[str] = set()
    for s in sessions:
        if not s.active:
            continue
        if s.flow == "capture" and not same(s.endpoint, cable_output):
            key = f"call_app_mic:{s.app}"
            text = (
                f"{s.app} is using your real microphone ({s.endpoint}). "
                f"Set {s.app}'s microphone to CABLE Output."
            )
        elif s.flow == "render" and same(s.endpoint, cable_input):
            key = f"call_app_speaker:{s.app}"
            text = f"{s.app}'s speaker is set to CABLE Input. Set it to your laptop speakers."
        elif s.flow == "render" and headphones and same(s.endpoint, headphones):
            # First Phase 4 call: Meet's speaker on "Default" followed Windows' default
            # output (the AirPods), so the host heard the original under the translation.
            key = f"call_app_speaker:{s.app}"
            text = (
                f"{s.app} is playing into your headphones, so you hear them untranslated too. "
                f"Set {s.app}'s speaker to your laptop speakers (not Default)."
            )
        else:
            continue
        if key not in seen:
            seen.add(key)
            problems.append((key, text))
    return problems


# ----------------------------------------------------------------- Windows
def _ancestors(pid: int) -> tuple[str, list[str]]:
    import psutil

    try:
        proc = psutil.Process(pid)
        name = proc.name()
        parents = []
        for p in proc.parents():
            try:
                parents.append(p.name())
            except psutil.Error:
                break
        return _clean(name), [_clean(n) for n in parents]
    except psutil.Error:
        return "", []


def own_process_tree(pid: int | None = None) -> set[int]:
    """Mozhi's PID and all its children (WebView2 included)."""
    import psutil

    pid = pid or os.getpid()
    try:
        return {pid, *(c.pid for c in psutil.Process(pid).children(recursive=True))}
    except psutil.Error:
        return {pid}


def _session_controls(flow=None):
    """Yield (endpoint name, IAudioSessionControl2) for every session on every active output
    (or on every active endpoint of `flow`)."""
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import (
        AudioUtilities,
        IAudioSessionControl2,
        IAudioSessionManager2,
    )

    from mozhi.audio.devices import Flow, list_endpoints

    enum = AudioUtilities.GetDeviceEnumerator()
    for ep in list_endpoints(flow or Flow.RENDER, refresh=False):
        try:
            dev = enum.GetDevice(ep.id)
            mgr = dev.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None).QueryInterface(
                IAudioSessionManager2
            )
            sessions = mgr.GetSessionEnumerator()
            for i in range(sessions.GetCount()):
                ctl = sessions.GetSession(i)
                if ctl is not None:
                    yield ep.name, ctl.QueryInterface(IAudioSessionControl2)
        except Exception:  # endpoint vanished mid-scan
            continue


def list_sessions() -> list[SessionInfo]:
    from pycaw.pycaw import IAudioMeterInformation, ISimpleAudioVolume

    result = []
    for endpoint_name, ctl in _session_controls():
        try:
            pid = int(ctl.GetProcessId())
            name, parents = _ancestors(pid) if pid else ("", [])
            peak = float(ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
            volume = float(ctl.QueryInterface(ISimpleAudioVolume).GetMasterVolume())
            try:
                display = ctl.GetDisplayName() or ""
            except Exception:
                display = ""
            result.append(SessionInfo(pid, name, parents, endpoint_name, peak, volume, display))
        except Exception:
            continue
    return result


def scan_call_app_audio(own_pids: set[int] | None = None) -> list[CallAppAudio]:
    """Every call-app audio session on every microphone and output."""
    from mozhi.audio.devices import Flow

    own_pids = own_pids or set()
    found: list[CallAppAudio] = []
    for flow in (Flow.CAPTURE, Flow.RENDER):
        for endpoint_name, ctl in _session_controls(flow):
            try:
                pid = int(ctl.GetProcessId())
                if not pid or pid in own_pids:
                    continue
                name, parents = _ancestors(pid)
                app = call_app_of(SessionInfo(pid, name, parents))
                if app:
                    active = int(ctl.GetState()) == 1  # AudioSessionStateActive
                    found.append(CallAppAudio(app, str(flow), endpoint_name, active))
            except Exception:
                continue
    return found


def scan_listening_to(own_pid: int | None = None) -> list[str]:
    return listening_to(list_sessions(), own_process_tree(own_pid))


def _matches_app(name: str, parents: list[str], app: str) -> bool:
    app = _clean(app)
    return name == app or app in parents


def set_app_volume(app: str, scalar: float) -> dict[tuple[str, int], float]:
    """Set the session volume of every session belonging to `app` (process name,
    e.g. "chrome"), on every endpoint. Returns the previous volumes, keyed by
    (endpoint name, pid), so `restore_app_volume` can put them back.
    """
    from pycaw.pycaw import ISimpleAudioVolume

    previous: dict[tuple[str, int], float] = {}
    for endpoint_name, ctl in _session_controls():
        try:
            pid = int(ctl.GetProcessId())
            if not pid:
                continue
            name, parents = _ancestors(pid)
            if not _matches_app(name, parents, app):
                continue
            vol = ctl.QueryInterface(ISimpleAudioVolume)
            previous[(endpoint_name, pid)] = float(vol.GetMasterVolume())
            vol.SetMasterVolume(float(scalar), None)
        except Exception:
            continue
    return previous


def restore_app_volume(previous: dict[tuple[str, int], float]) -> int:
    """Put session volumes back to what `set_app_volume` returned. Returns how many."""
    from pycaw.pycaw import ISimpleAudioVolume

    restored = 0
    for endpoint_name, ctl in _session_controls():
        try:
            key = (endpoint_name, int(ctl.GetProcessId()))
            if key in previous:
                ctl.QueryInterface(ISimpleAudioVolume).SetMasterVolume(previous[key], None)
                restored += 1
        except Exception:
            continue
    return restored
