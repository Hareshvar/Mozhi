"""Windows audio endpoint helpers: find devices, endpoint mute/volume, session ducking.

Endpoint mute (IAudioEndpointVolume) is what Mozhi asks the user to use on the
laptop speakers. App/session mute is NOT used for that: it silences the
process-loopback capture as well.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

# pycaw warns on every device that lacks some optional property; harmless.
warnings.filterwarnings("ignore", message="COMError attempting to get property", module="pycaw")

import sounddevice as sd  # noqa: E402
from pycaw.pycaw import AudioUtilities  # noqa: E402
from pycaw.utils import AudioDeviceState  # noqa: E402

WASAPI = "Windows WASAPI"


@dataclass
class OutputDevice:
    sd_index: int  # sounddevice index (WASAPI host API)
    name: str  # Windows friendly name, e.g. "Speakers (Realtek(R) Audio)"
    endpoint_id: str | None


def _wasapi_index() -> int:
    for i, h in enumerate(sd.query_hostapis()):
        if h["name"] == WASAPI:
            return i
    raise RuntimeError("WASAPI host API not found")


def list_outputs() -> list[OutputDevice]:
    """Active render endpoints, as playable sounddevice WASAPI devices."""
    sd._terminate()
    sd._initialize()  # pick up newly plugged devices
    api = _wasapi_index()
    ids = {
        d.FriendlyName: d.id
        for d in AudioUtilities.GetAllDevices()
        if d.state == AudioDeviceState.Active
    }
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["hostapi"] == api and d["max_output_channels"] > 0:
            out.append(OutputDevice(i, d["name"], ids.get(d["name"])))
    return out


def list_inputs() -> list[tuple[int, str]]:
    api = _wasapi_index()
    return [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if d["hostapi"] == api and d["max_input_channels"] > 0
    ]


def find_output(name_part: str) -> OutputDevice | None:
    name_part = name_part.lower()
    return next((d for d in list_outputs() if name_part in d.name.lower()), None)


def default_output() -> OutputDevice:
    name = AudioUtilities.GetSpeakers().FriendlyName
    return next(d for d in list_outputs() if d.name == name)


def _endpoint(endpoint_id: str):
    for d in AudioUtilities.GetAllDevices():
        if d.id == endpoint_id:
            return d.EndpointVolume
    raise LookupError(endpoint_id)


def get_mute(endpoint_id: str) -> bool:
    return bool(_endpoint(endpoint_id).GetMute())


def set_mute(endpoint_id: str, mute: bool) -> None:
    _endpoint(endpoint_id).SetMute(int(mute), None)


def get_volume(endpoint_id: str) -> float:
    return float(_endpoint(endpoint_id).GetMasterVolumeLevelScalar())


def set_volume(endpoint_id: str, scalar: float) -> None:
    _endpoint(endpoint_id).SetMasterVolumeLevelScalar(float(scalar), None)


def same_endpoint(a: OutputDevice, b: OutputDevice) -> bool:
    """True when Mozhi's output and the muted call speaker are one Windows endpoint
    (common with wired 3.5 mm headphones on Realtek jacks). Then muting would also
    mute Mozhi, so the session-ducking fallback is needed."""
    return (a.endpoint_id or a.name) == (b.endpoint_id or b.name)


def set_session_volume(pid: int, scalar: float) -> int:
    """Duck every audio session owned by `pid` (fallback for the same-endpoint case).
    Returns how many sessions were changed."""
    n = 0
    for s in AudioUtilities.GetAllSessions():
        if s.ProcessId == pid:
            s.SimpleAudioVolume.SetMasterVolume(float(scalar), None)
            n += 1
    return n
