"""Pre-call routing check (F20, Architecture.md §8).

Runs when the host presses Start translating, and from Settings. Every item is
pass, warn or block; any block stops the call from starting.

`evaluate(facts)` is pure (unit-tested with made-up facts); `gather_facts()`
reads Windows and asks Sarvam.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import asdict, dataclass, field

from mozhi.audio.devices import (
    CABLE_INPUT,
    CABLE_OUTPUT,
    Endpoint,
    Flow,
    find_cable,
    is_bluetooth_handsfree,
    match_endpoint,
    same_endpoint,
)
from mozhi.audio.sessions import CallAppAudio, call_app_problems

log = logging.getLogger(__name__)

PASS, WARN, BLOCK = "pass", "warn", "block"
MIN_WINDOWS_BUILD = 19041  # Windows 10 2004: process loopback capture

KEY_OK, KEY_MISSING, KEY_REFUSED, KEY_NO_CREDITS, KEY_UNREACHABLE = (
    "ok",
    "missing",
    "refused",
    "no_credits",
    "unreachable",
)


@dataclass
class Check:
    id: str
    level: str  # pass | warn | block
    text: str
    action: str = ""  # mute_speakers | setup:<step> | settings:devices


@dataclass
class Facts:
    endpoints: list[Endpoint]
    mic: str | None
    headphones: str | None
    laptop_speakers: str | None
    speakers_muted: bool | None = None
    other_apps: list[str] = field(default_factory=list)
    key: str = KEY_OK
    windows_build: int = 0
    call_app_audio: list[CallAppAudio] = field(default_factory=list)
    you_speak: str = "en"
    they_speak: str = "ta"


def evaluate(f: Facts) -> list[Check]:
    checks: list[Check] = []

    def add(cid: str, level: str, text: str, action: str = "") -> None:
        checks.append(Check(cid, level, text, action))

    # Languages
    if f.you_speak == f.they_speak:
        add("languages", BLOCK, "Pick two different languages.")

    # VB-CABLE
    cable_in, cable_out = find_cable(f.endpoints)
    if cable_in and cable_out:
        add("cable", PASS, "VB-CABLE is installed.")
    else:
        add(
            "cable",
            BLOCK,
            "VB-CABLE isn't installed. Mozhi needs it to send your translated voice into the call.",
            "setup:cable",
        )

    # Headphones (Mozhi's output)
    speakers = (
        match_endpoint(f.endpoints, f.laptop_speakers, Flow.RENDER) if f.laptop_speakers else None
    )
    phones = match_endpoint(f.endpoints, f.headphones, Flow.RENDER) if f.headphones else None
    wired = False
    if not f.headphones:
        add("headphones", BLOCK, "Choose your headphones in Settings.", "settings:devices")
    elif phones is None:
        add(
            "headphones",
            BLOCK,
            f"Your headphones ({f.headphones}) aren't connected. Connect them and check again.",
        )
    elif CABLE_INPUT.casefold() in phones.name.casefold():
        add(
            "headphones",
            BLOCK,
            "Mozhi's output is set to CABLE Input. Choose your headphones.",
            "settings:devices",
        )
    elif speakers is not None and same_endpoint(speakers, phones):
        wired = True
        add(
            "headphones",
            WARN,
            "With wired headphones you'll hear the other person faintly under the "
            "translation. Use Bluetooth or USB headphones to hear only the translation.",
        )
    else:
        add("headphones", PASS, f"Translations play in {phones.name}.")

    # Laptop speakers muted (not needed with the wired fallback: they are the headphones)
    if not wired:
        if not f.laptop_speakers or speakers is None:
            add(
                "speakers",
                WARN,
                "Mozhi can't find your laptop speakers, so it can't check they're muted.",
                "settings:devices",
            )
        elif f.speakers_muted is False:
            add(
                "speakers",
                WARN,
                "Your laptop speakers are on. Mute them so the other person isn't heard "
                "in the room.",
                "mute_speakers",
            )
        else:
            add("speakers", PASS, "Laptop speakers are muted.")

    # Microphone
    mic = match_endpoint(f.endpoints, f.mic, Flow.CAPTURE) if f.mic else None
    if not f.mic:
        add("mic", BLOCK, "Choose your microphone in Settings.", "settings:devices")
    elif mic is None:
        add("mic", BLOCK, f"Your microphone ({f.mic}) isn't connected.")
    elif CABLE_OUTPUT.casefold() in mic.name.casefold():
        add(
            "mic",
            BLOCK,
            "Mozhi's microphone is set to CABLE Output. Choose your real microphone.",
            "settings:devices",
        )
    elif is_bluetooth_handsfree(mic):
        add(
            "mic",
            WARN,
            "You're using a Bluetooth headset mic. It lowers the sound quality of your "
            "headphones. Use the laptop's built-in mic instead.",
            "settings:devices",
        )
    else:
        add("mic", PASS, f"Listening to you on {mic.name}.")

    # Other apps making sound
    if f.other_apps:
        add(
            "other_apps",
            WARN,
            "Other apps are playing sound and Mozhi will hear them too: "
            + ", ".join(f.other_apps)
            + ". Close or pause them.",
        )
    else:
        add("other_apps", PASS, "No other apps are playing sound.")

    # Sarvam key
    key_texts = {
        KEY_OK: (PASS, "Sarvam key works.", ""),
        KEY_MISSING: (BLOCK, "Add your Sarvam API key.", "setup:key"),
        KEY_REFUSED: (BLOCK, "Sarvam refused your API key. Check it in Settings.", "setup:key"),
        KEY_NO_CREDITS: (BLOCK, "Your Sarvam credits have run out. Top up and try again.", ""),
        KEY_UNREACHABLE: (
            BLOCK,
            "Can't reach Sarvam. Check your internet connection and try again.",
            "",
        ),
    }
    level, text, action = key_texts.get(f.key, key_texts[KEY_UNREACHABLE])
    add("key", level, text, action)

    # Windows version
    if f.windows_build and f.windows_build < MIN_WINDOWS_BUILD:
        add(
            "windows",
            BLOCK,
            "Mozhi needs Windows 10 version 2004 or later (to hear the call without "
            "hearing itself). Update Windows.",
        )
    else:
        add("windows", PASS, "Windows version is supported.")

    # The call app's own mic and speaker, if it has opened audio already
    own_output = phones.name if phones is not None and not wired else None
    for cid, text in call_app_problems(f.call_app_audio, headphones=own_output):
        add(cid, BLOCK if cid.startswith("call_app_mic") else WARN, text, "setup:apps")

    return checks


def blocked(checks: list[Check]) -> bool:
    return any(c.level == BLOCK for c in checks)


def as_dicts(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]


# ----------------------------------------------------------------- Windows / Sarvam
def _windows_facts(settings: dict) -> dict:
    """Device facts; runs on a COM worker thread."""
    from mozhi.audio.com import com_initialized
    from mozhi.audio.devices import get_mute, list_endpoints
    from mozhi.audio.sessions import (
        list_sessions,
        listening_to,
        own_process_tree,
        scan_call_app_audio,
    )

    with com_initialized():
        endpoints = list_endpoints()
        devices = settings.get("devices") or {}
        speakers_name = devices.get("laptop_speakers")
        speakers = match_endpoint(endpoints, speakers_name, Flow.RENDER) if speakers_name else None
        muted = None
        if speakers is not None:
            try:
                muted = get_mute(speakers.id)
            except Exception:  # noqa: BLE001
                muted = None
        own = own_process_tree()
        try:
            others = listening_to(list_sessions(), own)
        except Exception:  # noqa: BLE001
            others = []
        try:
            app_audio = scan_call_app_audio(own)
        except Exception:  # noqa: BLE001
            app_audio = []
        return {
            "endpoints": endpoints,
            "speakers_muted": muted,
            "other_apps": others,
            "call_app_audio": app_audio,
        }


async def key_status(api_key: str | None) -> str:
    from mozhi.sarvam.client import AuthError, CreditsError, SarvamClient, SarvamError

    if not api_key:
        return KEY_MISSING
    client = SarvamClient(api_key, retries=0, timeout=5.0)
    try:
        await client.check_key()
        return KEY_OK
    except AuthError:
        return KEY_REFUSED
    except CreditsError:
        return KEY_NO_CREDITS
    except SarvamError as exc:
        log.info("key check: %s", exc)
        return KEY_UNREACHABLE
    finally:
        await client.aclose()


async def gather_facts(settings: dict, api_key: str | None) -> Facts:
    win, key = await asyncio.gather(
        asyncio.to_thread(_windows_facts, settings), key_status(api_key)
    )
    devices = settings.get("devices") or {}
    langs = settings.get("languages") or {}
    return Facts(
        endpoints=win["endpoints"],
        mic=devices.get("mic"),
        headphones=devices.get("headphones"),
        laptop_speakers=devices.get("laptop_speakers"),
        speakers_muted=win["speakers_muted"],
        other_apps=win["other_apps"],
        key=key,
        windows_build=sys.getwindowsversion().build if sys.platform == "win32" else 0,
        call_app_audio=win["call_app_audio"],
        you_speak=langs.get("you_speak", "en"),
        they_speak=langs.get("they_speak", "ta"),
    )


async def run_check(settings: dict, api_key: str | None) -> list[Check]:
    checks = evaluate(await gather_facts(settings, api_key))
    log.info(
        "pre-call check: %s",
        ", ".join(f"{c.id}={c.level}" for c in checks),
    )
    return checks
