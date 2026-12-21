"""The bridge between the web UI and Mozhi's engine (Architecture.md §10.3).

JS -> Python: `window.pywebview.api.<method>(...)` calls the public methods of
`Api` (each returns a JSON-able value; pywebview runs them on worker threads).

Python -> JS: `window.mozhiEvent(event)` with event = {"type": ..., ...}:
    caption        one turn's caption (created and updated as the turn goes)
    status         listening | translating | paused | offline | headphones
    warning        {id, text, action, level}; warning_cleared {id}
    listening_to   {apps}
    catching_up    {active}
    started, ended the call's start and end (main and live windows)
    readback       a number read-back card or question (features.readback.Card)
    intro          {played, auto}: the consent line
    flagged        {side, turn, flagged}
    cost           {inr}: what the call has cost so far
    summary        {call_id, state: working | done | failed, error}

The API key never goes to the page: the UI only learns whether one is saved,
and a masked form of it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import threading
import time
import webbrowser
from pathlib import Path

from mozhi import __version__, config, secrets
from mozhi.engine.routing import LANGUAGE_NAMES, LANGUAGES

log = logging.getLogger(__name__)

VB_CABLE_URL = "https://vb-audio.com/Cable/"
SARVAM_KEYS_URL = "https://dashboard.sarvam.ai"
ALLOWED_URLS = (VB_CABLE_URL, SARVAM_KEYS_URL, "ms-settings:notifications", "ms-settings:sound")

# Bulbul v4 Flash voices (F14). Each was checked to speak Tamil, Hindi and English
# (21 Dec 2026). Sarvam lists no gender; it's given here from the voice's name, and
# the host confirms by listening. "made_for" is the language Sarvam built it for:
# Sarvam has no female Tamil voice, so the female voices are Hindi, English or Telugu
# voices speaking Tamil.
VOICES = [
    {"id": "vijay_ta_narration", "label": "Vijay · narration", "gender": "male", "made_for": "ta"},
    {"id": "aravind_ta_ads", "label": "Aravind · bright", "gender": "male", "made_for": "ta"},
    {"id": "gokul_ta_narration", "label": "Gokul · narration", "gender": "male", "made_for": "ta"},
    {"id": "aravind_ta_suspense", "label": "Aravind · low", "gender": "male", "made_for": "ta"},
    {"id": "shubh_enhi_ads", "label": "Shubh · bright", "gender": "male", "made_for": "en hi"},
    {
        "id": "rahul_hi_conversational",
        "label": "Rahul · conversational",
        "gender": "male",
        "made_for": "hi",
    },
    {
        "id": "simran_en_conversation",
        "label": "Simran · conversational",
        "gender": "female",
        "made_for": "en",
    },
    {"id": "ishita_en_customer", "label": "Ishita · clear", "gender": "female", "made_for": "en"},
    {
        "id": "ritu_hi_conversation",
        "label": "Ritu · conversational",
        "gender": "female",
        "made_for": "hi",
    },
    {
        "id": "roopa_hi_conversational",
        "label": "Roopa · warm",
        "gender": "female",
        "made_for": "hi",
    },
    {
        "id": "kavitha_te_conversation",
        "label": "Kavitha · conversational",
        "gender": "female",
        "made_for": "te",
    },
]


def mask_key(key: str | None) -> str:
    if not key:
        return ""
    return f"{key[:3]}…{key[-4:]}" if len(key) > 10 else "…"


class EventPump:
    """Sends events to the page(s) on its own thread, so the engine never waits on the UI."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._windows: dict[str, object] = {}
        self._thread = threading.Thread(target=self._run, name="ui-events", daemon=True)
        self._thread.start()

    def attach(self, name: str, window) -> None:
        self._windows[name] = window

    def detach(self, name: str) -> None:
        self._windows.pop(name, None)

    def push(self, event: dict, to: tuple[str, ...] = ("main", "live")) -> None:
        self._q.put((event, to))

    def _run(self) -> None:
        while True:
            event, to = self._q.get()
            payload = json.dumps(event, ensure_ascii=False)
            for name in to:
                window = self._windows.get(name)
                if window is None:
                    continue
                try:
                    window.evaluate_js(f"window.mozhiEvent && window.mozhiEvent({payload})")
                except Exception as exc:  # noqa: BLE001 - window closing
                    log.debug("event to %s window failed: %s", name, exc)


class CaptionMapper:
    """Turns the session's per-side events into caption events for the live window."""

    def __init__(self, you_speak: str, they_speak: str, push):
        self.langs = {"you": (you_speak, they_speak), "them": (they_speak, you_speak)}
        self.push = push
        self._captions: dict[tuple[str, int], dict] = {}
        self._announced: set[int] = set()  # outgoing turns that are Mozhi's own lines

    def _caption(self, side: str, turn: int) -> dict:
        key = (side, turn)
        if key not in self._captions:
            source, target = self.langs[side]
            self._captions[key] = {
                "type": "caption",
                "id": f"{side}-{turn}",
                "side": side,
                "turn": turn,
                "source_lang": source,
                "target_lang": target,
                "time": time.strftime("%H:%M"),
                "source": "",
                "target": "",
                "state": "listening",
                "note": "",
                "numbers": [],
                "mismatch": [],
                "flagged": False,
            }
        return self._captions[key]

    def handle(self, side: str, kind: str, data: dict) -> None:
        if side not in self.langs:
            return
        if kind == "catching_up":
            self.push({"type": "catching_up", "side": side, "active": bool(data.get("active"))})
            return
        if kind == "fatal":
            self.push(
                {
                    "type": "warning",
                    "id": "fatal",
                    "text": _fatal_text(data.get("error_type", "")),
                    "action": "",
                    "level": "block",
                }
            )
            return
        turn = data.get("turn")
        if not isinstance(turn, int):
            return
        if side == "you" and (kind == "announce" or turn in self._announced):
            self._announcement(turn, kind, data)
            return
        c = self._caption(side, turn)
        if kind == "speech_start":
            c["state"] = "listening"
        elif kind == "partial":
            if side == "you" or not c["source"]:
                c["source"] = data.get("text", "")
        elif kind == "speech_end":
            c["state"] = "translating"
        elif kind == "text":
            c["source"] = data.get("source") or c["source"]
            c["target"] = data.get("target", "")
        elif kind == "source_text":
            c["source"] = data.get("source", "") or c["source"]
        elif kind == "voice_start":
            c["state"] = "speaking"
        elif kind in ("dropped", "missed"):
            c["note"] = _note(data.get("reason", "missed"))
        elif kind == "turn_done":
            c["source"] = data.get("source_text") or c["source"]
            c["target"] = data.get("target_text") or c["target"]
            c["state"] = "done"
            if data.get("dropped"):
                c["note"] = _note(data["dropped"])
            elif data.get("error"):
                c["note"] = "Not translated: Sarvam didn't answer in time."
            numbers = data.get("numbers") or {}
            c["numbers"] = [v.get("text") for v in numbers.get("target", []) if v.get("text")]
            c["mismatch"] = numbers.get("mismatch", [])
            c["flagged"] = bool(data.get("flagged"))
            if not c["source"] and not c["target"]:
                c["state"] = "empty"  # noise with no words: the page removes it
            self._captions.pop((side, turn), None)
        else:
            return
        self.push(dict(c))

    def _announcement(self, turn: int, kind: str, data: dict) -> None:
        """Mozhi's own lines (the consent line, "please repeat") as captions."""
        self._announced.add(turn)
        _, target = self.langs["you"]
        if kind not in ("announce", "voice_start", "turn_done"):
            return
        state = {"announce": "translating", "voice_start": "speaking"}.get(kind, "done")
        what = data.get("kind") or data.get("announcement") or ""
        self.push(
            {
                "type": "caption",
                "id": f"mozhi-{turn}",
                "side": "mozhi",
                "turn": turn,
                "source_lang": target,
                "target_lang": target,
                "time": time.strftime("%H:%M"),
                "source": {
                    "consent": "Intro line",
                    "repeat": "Asked them to repeat the number",
                }.get(what, ""),
                "target": data.get("text") or data.get("target_text") or "",
                "state": state,
                "note": data.get("dropped") and _note(data["dropped"]) or "",
                "numbers": [],
                "mismatch": [],
                "flagged": False,
            }
        )


def _note(reason: str) -> str:
    return {
        "echo": "Not played: your own voice coming back through the call.",
        "missed": "Not played: Mozhi was too far behind ([missed speech]).",
        "paused": "Not sent: paused.",
        "offline": "Not translated: Sarvam was offline.",
    }.get(reason, f"Not played: {reason}.")


def _fatal_text(error_type: str) -> str:
    if error_type == "CreditsError":
        return "Your Sarvam credits have run out. The call has stopped translating."
    return "Sarvam refused the API key. The call has stopped translating. Check it in Settings."


class CallRunner:
    """Runs one CallSession on its own thread and event loop."""

    def __init__(self, cfg, api_key: str, on_event, on_done):
        self.cfg = cfg
        self._api_key = api_key
        self._on_event = on_event
        self._on_done = on_done
        self.session = None
        self._ready = threading.Event()
        self.error: str = ""
        self._thread = threading.Thread(target=self._run, name="call", daemon=True)

    def start(self, timeout: float = 15.0) -> None:
        self._thread.start()
        self._ready.wait(timeout)

    def _run(self) -> None:
        from mozhi.audio.com import com_initialized

        with com_initialized():
            try:
                asyncio.run(self._main())
            except Exception as exc:  # noqa: BLE001
                log.exception("call failed")
                self.error = str(exc) or type(exc).__name__
            finally:
                self._ready.set()
                self._on_done(self)

    async def _main(self) -> None:
        from mozhi.engine.session import CallSession
        from mozhi.sarvam.client import SarvamClient

        async with SarvamClient(self._api_key) as client:
            await client.warm_up()
            self.session = CallSession(self.cfg, client, on_event=self._event)
            await self.session.run()

    def _event(self, side: str, kind: str, data: dict) -> None:
        if side == "call" and kind == "started":
            self._ready.set()
        self._on_event(side, kind, data)

    def stop(self) -> None:
        if self.session is not None:
            self.session.stop()

    def join(self, timeout: float = 15.0) -> None:
        self._thread.join(timeout)


class Api:
    """Methods the page can call. Attributes starting with _ are hidden from JS."""

    def __init__(
        self, pump: EventPump | None = None, open_live=None, close_live=None, save_dialog=None
    ):
        self._pump = pump or EventPump()
        self._open_live = open_live  # callbacks set by app.py
        self._close_live = close_live
        self._save_dialog = save_dialog  # (suggested file name) -> chosen path or None
        self._summarizing: set[str] = set()
        self._runner: CallRunner | None = None
        self._lock = threading.Lock()
        self._last_call: dict = {}
        self._mapper: CaptionMapper | None = None

    # ---- state and settings ----

    def get_state(self) -> dict:
        settings = config.load_settings()
        key = secrets.load_api_key()
        return {
            "version": __version__,
            "settings": settings,
            "key_saved": bool(key),
            "key_masked": mask_key(key),
            "key_from_env": bool(os.environ.get("SARVAM_API_KEY")),
            "languages": [{"code": c, "name": LANGUAGE_NAMES[c]} for c in LANGUAGES],
            "voices": VOICES,
            "default_voices": _default_voices(),
            "in_call": self._runner is not None,
            "last_call": self._last_call,
            "glossary": _glossary().load_saved(),
            "month_cost": _month_cost(),
        }

    def get_live_state(self) -> dict:
        """What the live window shows when it opens (events before that are missed)."""
        runner = self._runner
        session = runner.session if runner else None
        started = session.started_at if session else None
        return {
            "settings": config.load_settings(),
            "status": session.status if session else "starting",
            "warnings": [{"id": k, **v} for k, v in session.active_warnings.items()]
            if session
            else [],
            "listening_to": list(session.listening_to) if session else [],
            "started_ms": int(started.timestamp() * 1000) if started else None,
            "intro_played": session.intro_played if session else False,
            "consent": "mozhi" if config.load_settings().get("consent_line", True) else "self",
            "cost": round(session.client.usage.cost_inr(), 2) if session else 0.0,
        }

    def save_settings(self, partial: dict) -> dict:
        settings = config.load_settings()
        for key, value in (partial or {}).items():
            if key not in config.DEFAULT_SETTINGS:
                continue
            if isinstance(value, dict) and isinstance(settings.get(key), dict):
                settings[key].update(value)
            else:
                settings[key] = value
        config.save_settings(settings)
        return settings

    def save_glossary(self, items: list) -> list:
        """The saved glossary (applied to every call)."""
        return _glossary().save_saved(items or [])

    def list_devices(self) -> dict:
        from mozhi.audio.com import com_initialized
        from mozhi.audio.devices import (
            Flow,
            find_cable,
            get_mute,
            is_bluetooth,
            is_bluetooth_handsfree,
            list_endpoints,
        )

        with com_initialized():
            endpoints = list_endpoints(refresh=self._runner is None)
            cable_in, cable_out = find_cable(endpoints)

            def info(e):
                muted = None
                if e.flow == Flow.RENDER:
                    try:
                        muted = get_mute(e.id)
                    except Exception:  # noqa: BLE001
                        muted = None
                return {
                    "name": e.name,
                    "bluetooth": is_bluetooth(e),
                    "handsfree": is_bluetooth_handsfree(e),
                    "muted": muted,
                }

            not_cable = [e for e in endpoints if "cable" not in e.name.casefold()]
            return {
                "cable": bool(cable_in and cable_out),
                "outputs": [info(e) for e in not_cable if e.flow == Flow.RENDER],
                "mics": [info(e) for e in not_cable if e.flow == Flow.CAPTURE],
            }

    def save_api_key(self, key: str) -> dict:
        from mozhi.engine.precheck import KEY_OK, key_status
        from mozhi.logging_setup import register_secret

        key = (key or "").strip()
        if not key:
            return {"ok": False, "status": "missing"}
        register_secret(key)
        status = asyncio.run(key_status(key))
        if status != KEY_OK:
            return {"ok": False, "status": status}
        secrets.save_api_key(key)
        return {"ok": True, "status": status, "masked": mask_key(key)}

    def mute_laptop_speakers(self, mute: bool = True) -> dict:
        from mozhi.audio.com import com_initialized
        from mozhi.audio.devices import Flow, find_endpoint, set_mute

        name = (config.load_settings().get("devices") or {}).get("laptop_speakers")
        if not name:
            return {"ok": False, "reason": "Choose your laptop speakers first."}
        with com_initialized():
            ep = find_endpoint(name, Flow.RENDER)
            if ep is None:
                return {"ok": False, "reason": "Laptop speakers not found."}
            set_mute(ep.id, bool(mute))
        if mute and self._runner and self._runner.session:
            self._runner.session.mute_speakers()  # clears the live warning
        return {"ok": True}

    def unmute_laptop_speakers(self) -> dict:
        """After the call (LIFE-05): sound back on the laptop speakers."""
        if self._runner is not None:
            return {"ok": False, "reason": "Not during a call."}
        return self.mute_laptop_speakers(False)

    def open_url(self, url: str) -> bool:
        if url not in ALLOWED_URLS:
            return False
        if url.startswith("ms-settings:"):
            os.startfile(url)  # noqa: S606 - fixed Windows settings pages only
        else:
            webbrowser.open(url)
        return True

    def open_folder(self, path: str) -> bool:
        p = Path(path)
        try:
            p.resolve().relative_to(config.calls_dir().resolve())
        except ValueError:
            return False  # only Mozhi's own call folders
        if p.is_dir():
            os.startfile(str(p))  # noqa: S606
            return True
        return False

    # ---- checks and sound tests ----

    def run_check(self) -> dict:
        from mozhi.engine.precheck import as_dicts, blocked, run_check

        checks = asyncio.run(run_check(config.load_settings(), secrets.load_api_key()))
        return {"checks": as_dicts(checks), "blocked": blocked(checks)}

    def preview_voice(self, lang: str, voice: str | None = None) -> dict:
        from mozhi.ui import soundtest

        out = self._output()
        if not out:
            return {"ok": False, "reason": "Choose your headphones first."}
        return self._guard(lambda: soundtest.preview_voice(self._key(), lang, voice, out))

    def test_mic(self) -> dict:
        from mozhi.ui import soundtest

        settings = config.load_settings()
        mic = (settings.get("devices") or {}).get("mic")
        lang = (settings.get("languages") or {}).get("you_speak", "en")
        if not mic:
            return {"ok": False, "reason": "Choose your microphone first."}
        return self._guard(lambda: soundtest.test_mic(self._key(), mic, lang))

    def test_cable(self) -> dict:
        from mozhi.ui import soundtest

        return self._guard(soundtest.test_cable)

    def test_headphones(self) -> dict:
        from mozhi.ui import soundtest

        out = self._output()
        if not out:
            return {"ok": False, "reason": "Choose your headphones first."}
        voice = (config.load_settings().get("voices") or {}).get("en")
        return self._guard(lambda: soundtest.test_headphones(self._key(), out, voice))

    def _output(self) -> str | None:
        return (config.load_settings().get("devices") or {}).get("headphones")

    def _key(self) -> str:
        key = secrets.load_api_key()
        if not key:
            raise RuntimeError("Add your Sarvam API key first.")
        return key

    def _guard(self, fn) -> dict:
        if self._runner is not None:
            return {"ok": False, "reason": "Not during a call."}
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            log.warning("sound test failed: %s", exc)
            return {"ok": False, "reason": str(exc)}

    # ---- the call ----

    def start_call(self, glossary: list[str] | None = None) -> dict:
        from mozhi.engine.session import CallConfig

        with self._lock:
            if self._runner is not None:
                return {"ok": False, "reason": "A call is already running."}
            settings = config.load_settings()
            key = secrets.load_api_key()
            if not key:
                return {"ok": False, "reason": "Add your Sarvam API key first."}
            words = [str(w).strip()[:60] for w in (glossary or []) if str(w).strip()]
            settings["last_glossary"] = words
            config.save_settings(settings)
            cap = settings.get("cost_cap") or {}
            langs, devices = settings["languages"], settings["devices"]
            voices = {k: v for k, v in (settings.get("voices") or {}).items() if v}
            cfg = CallConfig(
                you_speak=langs["you_speak"],
                they_speak=langs["they_speak"],
                mic=devices.get("mic") or "",
                headphones=devices.get("headphones") or "",
                laptop_speakers=devices.get("laptop_speakers") or "",
                voices={**_default_voices(), **voices},
                translating_tone=bool(settings.get("translating_tone", True)),
                switch_defaults=bool(settings.get("switch_default_devices", True)),
                glossary=[*_glossary().load_saved(), *words],
                glossary_words=words,
                readback=bool(settings.get("readback", True)),
                readback_every_number=bool(settings.get("readback_every_number", False)),
                consent="mozhi" if settings.get("consent_line", True) else "self",
                cost_cap_call=_positive(cap.get("per_call_inr")),
                cost_cap_month=_positive(cap.get("per_month_inr")),
                month_spent=_month_cost(),
            )
            self._mapper = CaptionMapper(cfg.you_speak, cfg.they_speak, self._pump.push)
            runner = CallRunner(cfg, key, self._on_call_event, self._on_call_done)
            self._runner = runner
        if self._open_live:
            self._open_live()
        runner.start()
        if runner.error:
            return {"ok": False, "reason": runner.error}
        return {"ok": True}

    def pause(self) -> bool:
        return self._session_call("pause")

    def resume(self) -> bool:
        return self._session_call("resume")

    def mute_speakers(self) -> bool:
        return self._session_call("mute_speakers")

    def end_call(self) -> bool:
        return self._session_call("stop")

    def play_intro(self) -> bool:
        return self._session_call("play_intro")

    def lift_cap(self) -> bool:
        return self._session_call("lift_cap")

    def readback(self, card_id: str, action: str) -> bool:
        if action not in ("correct", "repeat"):
            return False
        return self._session_call("readback_action", str(card_id), action)

    def flag_turn(self, side: str, turn: int, flagged: bool = True) -> bool:
        if side not in ("you", "them") or not isinstance(turn, int):
            return False
        return self._session_call("flag_turn", side, turn, bool(flagged))

    def _session_call(self, name: str, *args) -> bool:
        runner = self._runner
        if runner is None or runner.session is None:
            return False
        getattr(runner.session, name)(*args)
        return True

    # ---- history and the after-call screen ----

    def list_calls(self) -> list:
        from mozhi.storage.calls import list_calls

        return list_calls()

    def get_call(self, call_id: str) -> dict | None:
        from mozhi.storage.calls import call_dir, load_call

        call = load_call(call_id)
        if call is not None:
            call["summarizing"] = call_id in self._summarizing
            call["folder"] = str(call_dir(call_id))
        return call

    def delete_call(self, call_id: str) -> bool:
        from mozhi.storage.calls import delete_call

        if self._runner is not None and self._last_call.get("call_id") == call_id:
            return False
        return delete_call(call_id)

    def summarize(self, call_id: str) -> dict:
        """Write (or rewrite) a call's summary in the background; a "summary" event follows."""
        from mozhi.storage.calls import call_dir

        if call_dir(call_id) is None:
            return {"ok": False, "reason": "That call isn't on this laptop any more."}
        key = secrets.load_api_key()
        if not key:
            return {"ok": False, "reason": "Add your Sarvam API key first."}
        if call_id in self._summarizing:
            return {"ok": True}
        self._summarizing.add(call_id)
        self._pump.push({"type": "summary", "call_id": call_id, "state": "working"}, to=("main",))
        threading.Thread(
            target=self._summary_thread, args=(call_id, key), name="summary", daemon=True
        ).start()
        return {"ok": True}

    def _summary_thread(self, call_id: str, key: str) -> None:
        from mozhi.features.summary import SarvamSummary, summarize_call
        from mozhi.sarvam.client import SarvamClient
        from mozhi.storage.calls import load_call, save_summary, update_call

        async def run() -> tuple[dict, float]:
            async with SarvamClient(key) as client:
                call = load_call(call_id) or {}
                summary = await summarize_call(SarvamSummary(client), call)
                return summary, client.usage.cost_inr()

        event = {"type": "summary", "call_id": call_id}
        try:
            summary, cost = asyncio.run(run())
            summary["cost_inr"] = round(cost, 3)
            save_summary(call_id, summary)
            call = load_call(call_id) or {}
            update_call(
                call_id,
                cost_inr=round((call.get("cost_inr") or 0) + cost, 2),
                summary_cost_inr=round(cost, 3),
            )
            event["state"] = "done"
            log.info("summary written for %s (₹%.3f)", call_id, cost)
        except Exception as exc:  # noqa: BLE001 - the screen offers "Try again"
            log.warning("summary failed for %s: %s", call_id, exc)
            event.update(state="failed", error=_summary_error(exc))
        finally:
            self._summarizing.discard(call_id)
        self._pump.push(event, to=("main",))

    def copy_summary(self, call_id: str) -> dict:
        """Copy for WhatsApp: both languages, *bold* headings (counted for the metrics)."""
        from mozhi.features.summary import whatsapp_text
        from mozhi.storage.calls import load_call, update_call
        from mozhi.ui.clipboard import set_text

        call = load_call(call_id)
        if call is None or not call.get("summary"):
            return {"ok": False, "reason": "There's no summary to copy yet."}
        text = whatsapp_text(call["summary"], call)
        if not set_text(text):
            return {"ok": False, "reason": "The clipboard is busy. Try again."}
        update_call(call_id, copied=int(call.get("copied") or 0) + 1)
        return {"ok": True, "text": text}

    def save_transcript(self, call_id: str) -> dict:
        """Save transcript: a Markdown copy (summary first) wherever the host chooses."""
        from mozhi.features.summary import summary_markdown
        from mozhi.storage.calls import load_call, render_transcript

        call = load_call(call_id)
        if call is None:
            return {"ok": False, "reason": "That call isn't on this laptop any more."}
        if self._save_dialog is None:
            return {"ok": False, "reason": "Saving isn't available here."}
        path = self._save_dialog(f"Mozhi call {call_id}.md")
        if not path:
            return {"ok": False, "cancelled": True}
        summary_md = summary_markdown(call["summary"], call) if call.get("summary") else ""
        Path(path).write_text(render_transcript(call, summary_md), encoding="utf-8")
        return {"ok": True, "path": str(path)}

    def _on_call_event(self, side: str, kind: str, data: dict) -> None:
        if side == "call":
            if kind in (
                "status", "warning", "warning_cleared", "listening_to", "echo",
                "intro", "flagged", "cost",
            ):  # fmt: skip
                self._pump.push({"type": kind, **data})
            elif kind == "readback":
                self._pump.push({"type": "readback", **data}, to=("live",))
            elif kind == "started":
                self._last_call = {
                    "call_id": data.get("call_id", ""),
                    "folder": data.get("folder", ""),
                }
                self._pump.push({"type": "started", "wired": data.get("wired", False)})
            elif kind == "ended":
                self._last_call = {
                    "folder": data.get("folder", ""),
                    "call_id": data.get("call_id", ""),
                    "fatal": data.get("fatal"),
                }
            return
        if self._mapper is not None:
            self._mapper.handle(side, kind, data)

    def _on_call_done(self, runner: CallRunner) -> None:
        with self._lock:
            if self._runner is runner:
                self._runner = None
        ended = {"type": "ended", **self._last_call}
        if runner.error:
            ended["error"] = runner.error
        call_id = self._last_call.get("call_id")
        if not runner.error and call_id and config.load_settings().get("summary", True):
            from mozhi.storage.calls import load_call

            call = load_call(call_id) or {}
            if any(t.get("source") or t.get("target") for t in call.get("turns", [])):
                ended["summary"] = "working"
                self.summarize(call_id)
        self._pump.push(ended)
        if self._close_live:
            self._close_live()


def _glossary():
    from mozhi.features import glossary

    return glossary


def _month_cost() -> float:
    from datetime import date

    from mozhi.storage.calls import month_cost

    today = date.today()
    try:
        return month_cost(today.year, today.month)
    except OSError:
        return 0.0


def _positive(value) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _summary_error(exc: Exception) -> str:
    from mozhi.sarvam.client import AuthError, CreditsError

    if isinstance(exc, CreditsError):
        return "Your Sarvam credits have run out."
    if isinstance(exc, AuthError):
        return "Sarvam refused the API key."
    if "network" in str(exc).lower() or "busy" in str(exc).lower():
        return "Couldn't reach Sarvam. Check your connection and try again."
    return "The summary didn't come out right. Try again."


def _default_voices() -> dict[str, str]:
    from mozhi.sarvam.client import DEFAULT_VOICES

    return dict(DEFAULT_VOICES)
