"""Windows audio endpoints: list them, match by name, mute/volume, defaults.

Endpoint mute (IAudioEndpointVolume) is what Mozhi uses on the laptop
speakers. App/session mute is NOT used for that: it silences the
process-loopback capture as well (Architecture.md §3.2).

The pure functions at the top (name matching, same-endpoint, Bluetooth
hands-free, VB-CABLE lookup) work on `Endpoint` values only, so they can be
unit-tested with made-up device lists. The functions further down talk to
Windows.
"""

from __future__ import annotations

import threading
import unicodedata
import warnings
from dataclasses import dataclass
from enum import Enum, StrEnum

# pycaw warns on every device that lacks some optional property; harmless.
warnings.filterwarnings("ignore", message="COMError attempting to get property", module="pycaw")


class Flow(StrEnum):
    RENDER = "render"  # speakers, headphones, CABLE Input
    CAPTURE = "capture"  # microphones, CABLE Output


class Role(int, Enum):
    CONSOLE = 0  # "Default device"
    MULTIMEDIA = 1
    COMMUNICATIONS = 2  # "Default communications device"


@dataclass(frozen=True)
class Endpoint:
    id: str  # Windows endpoint ID, e.g. "{0.0.0.00000000}.{guid}"
    name: str  # friendly name, e.g. "Speakers (Realtek(R) Audio)"
    flow: Flow
    enumerator: str = ""  # PKEY_Device_EnumeratorName: BTHENUM, BTHHFENUM, USB, ROOT, ...
    device_desc: str = ""  # adapter name, e.g. "Rowdy's AirPods Hands-Free"
    sd_index: int | None = None  # sounddevice (WASAPI) index, None if not openable


# Property keys ("{fmtid} pid"), as pycaw reports them.
PKEY_DEVICE_FRIENDLY_NAME = "{A45C254E-DF1C-4EFD-8020-67D146A850E0} 14"
PKEY_DEVICE_ENUMERATOR_NAME = "{A45C254E-DF1C-4EFD-8020-67D146A850E0} 24"
PKEY_DEVICE_INTERFACE_FRIENDLY_NAME = "{B3F8FA53-0004-438E-9003-51A46E139BFC} 6"

BT_HANDSFREE_ENUMERATOR = "BTHHFENUM"
BT_ENUMERATORS = ("BTHENUM", "BTHHFENUM", "BTHLEDEVICE", "BTHLE")
CABLE_INPUT = "CABLE Input"
CABLE_OUTPUT = "CABLE Output"


# ----------------------------------------------------------------- pure logic
_REPLACEMENTS = {"’": "'", "‘": "'", "®": "(r)", "™": "(tm)"}


def normalize_name(name: str) -> str:
    """Fold the ways Windows and people write device names into one form.

    "Rowdy’s AirPods" == "Rowdy's AirPods", "Intel®" == "Intel(R)",
    case and repeated spaces ignored.
    """
    text = unicodedata.normalize("NFKC", name)
    for a, b in _REPLACEMENTS.items():
        text = text.replace(a, b)
    return " ".join(text.casefold().split())


def match_endpoint(
    endpoints: list[Endpoint], name_part: str, flow: Flow | None = None
) -> Endpoint | None:
    """First endpoint whose name contains `name_part` (normalized).

    An exact name match wins over a partial one, so "CABLE Input" never picks
    "CABLE In 16ch" and vice versa.
    """
    wanted = normalize_name(name_part)
    if not wanted:
        return None
    pool = [e for e in endpoints if flow is None or e.flow == flow]
    for e in pool:
        if normalize_name(e.name) == wanted:
            return e
    return next((e for e in pool if wanted in normalize_name(e.name)), None)


def same_endpoint(a: Endpoint, b: Endpoint) -> bool:
    """True when Mozhi's output and the (muted) laptop speakers are one Windows endpoint.

    Common with wired 3.5 mm jacks on some laptops. Muting it would mute Mozhi
    too, so the session-ducking fallback is used instead (Architecture.md §3.4).
    """
    return a.id == b.id


def is_bluetooth(e: Endpoint) -> bool:
    return e.enumerator.upper() in BT_ENUMERATORS


def is_bluetooth_handsfree(e: Endpoint) -> bool:
    """A Bluetooth headset mic in hands-free (HFP) mode.

    Using it forces the headset into narrowband call mode, which makes the
    English playback sound muffled. Detected by the BTHHFENUM enumerator, with
    a "Hands-Free" name check as a backup.
    """
    if e.flow != Flow.CAPTURE:
        return False
    if e.enumerator.upper() == BT_HANDSFREE_ENUMERATOR:
        return True
    text = normalize_name(f"{e.name} {e.device_desc}")
    return "hands-free" in text or "handsfree" in text


def find_cable(endpoints: list[Endpoint]) -> tuple[Endpoint | None, Endpoint | None]:
    """(CABLE Input render endpoint, CABLE Output capture endpoint). Ignores "CABLE In 16ch"."""
    cable_in = match_endpoint(endpoints, CABLE_INPUT, Flow.RENDER)
    cable_out = match_endpoint(endpoints, CABLE_OUTPUT, Flow.CAPTURE)
    return cable_in, cable_out


def flow_from_id(endpoint_id: str) -> Flow:
    """Endpoint IDs start with {0.0.0.…} for render and {0.0.1.…} for capture."""
    return Flow.CAPTURE if endpoint_id.startswith("{0.0.1.") else Flow.RENDER


# ----------------------------------------------------------------- Windows
WASAPI = "Windows WASAPI"

# PortAudio caches its device list; re-scanning (to see newly plugged devices)
# means restarting PortAudio, which kills every open stream. Mozhi's streams
# register here, and the re-scan is skipped while any is open.
_open_streams = 0
_open_lock = threading.Lock()


def stream_opened() -> None:
    global _open_streams
    with _open_lock:
        _open_streams += 1


def stream_closed() -> None:
    global _open_streams
    with _open_lock:
        _open_streams = max(0, _open_streams - 1)


def _wasapi_devices(refresh: bool) -> dict[tuple[str, Flow], int]:
    import sounddevice as sd

    with _open_lock:
        can_refresh = refresh and _open_streams == 0
        if can_refresh:
            sd._terminate()
            sd._initialize()
    api = next((i for i, h in enumerate(sd.query_hostapis()) if h["name"] == WASAPI), None)
    if api is None:
        return {}
    found: dict[tuple[str, Flow], int] = {}
    for i, d in enumerate(sd.query_devices()):
        if d["hostapi"] != api:
            continue
        key_name = normalize_name(d["name"])
        if d["max_output_channels"] > 0:
            found.setdefault((key_name, Flow.RENDER), i)
        if d["max_input_channels"] > 0:
            found.setdefault((key_name, Flow.CAPTURE), i)
    return found


def list_endpoints(flow: Flow | None = None, refresh: bool = True) -> list[Endpoint]:
    """Active Windows endpoints, with their sounddevice index when openable."""
    from pycaw.pycaw import AudioUtilities
    from pycaw.utils import AudioDeviceState

    sd_index = _wasapi_devices(refresh)
    result = []
    for dev in AudioUtilities.GetAllDevices():
        if dev.state != AudioDeviceState.Active or not dev.id:
            continue
        props = dev.properties or {}
        name = str(props.get(PKEY_DEVICE_FRIENDLY_NAME) or dev.FriendlyName or "")
        f = flow_from_id(dev.id)
        if flow is not None and f != flow:
            continue
        result.append(
            Endpoint(
                id=dev.id,
                name=name,
                flow=f,
                enumerator=str(props.get(PKEY_DEVICE_ENUMERATOR_NAME) or ""),
                device_desc=str(props.get(PKEY_DEVICE_INTERFACE_FRIENDLY_NAME) or ""),
                sd_index=sd_index.get((normalize_name(name), f)),
            )
        )
    return result


def find_endpoint(name_part: str, flow: Flow | None = None) -> Endpoint | None:
    return match_endpoint(list_endpoints(flow), name_part, flow)


def _imm_device(endpoint_id: str):
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetDeviceEnumerator().GetDevice(endpoint_id)


def _endpoint_volume(endpoint_id: str):
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    iface = _imm_device(endpoint_id).Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return iface.QueryInterface(IAudioEndpointVolume)


def endpoint_active(endpoint_id: str) -> bool:
    """Is the device still there and enabled (DEVICE_STATE_ACTIVE)?"""
    try:
        return int(_imm_device(endpoint_id).GetState()) == 1
    except Exception:  # unplugged devices can vanish from the enumerator
        return False


def get_mute(endpoint_id: str) -> bool:
    return bool(_endpoint_volume(endpoint_id).GetMute())


def set_mute(endpoint_id: str, mute: bool) -> None:
    _endpoint_volume(endpoint_id).SetMute(int(mute), None)


def get_volume(endpoint_id: str) -> float:
    """Endpoint master volume, 0.0–1.0 (the Windows volume slider)."""
    return float(_endpoint_volume(endpoint_id).GetMasterVolumeLevelScalar())


def set_volume(endpoint_id: str, scalar: float) -> None:
    _endpoint_volume(endpoint_id).SetMasterVolumeLevelScalar(float(scalar), None)


def get_default(flow: Flow, role: Role = Role.CONSOLE) -> str | None:
    """Endpoint ID of the Windows default device for `flow` and `role`."""
    from pycaw.pycaw import AudioUtilities

    data_flow = 0 if flow == Flow.RENDER else 1
    try:
        return (
            AudioUtilities.GetDeviceEnumerator()
            .GetDefaultAudioEndpoint(data_flow, int(role))
            .GetId()
        )
    except Exception:  # no device of that kind
        return None


def set_default(endpoint_id: str, roles: tuple[Role, ...] = (Role.CONSOLE, Role.COMMUNICATIONS)):
    """Make an endpoint the Windows default (used only for the WhatsApp fallback).

    Uses the undocumented IPolicyConfig interface (the one the Sound control
    panel uses), through pycaw.
    """
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities

    role_map = {
        Role.CONSOLE: ERole.eConsole,
        Role.MULTIMEDIA: ERole.eMultimedia,
        Role.COMMUNICATIONS: ERole.eCommunications,
    }
    AudioUtilities.SetDefaultDevice(endpoint_id, [role_map[r] for r in roles])
