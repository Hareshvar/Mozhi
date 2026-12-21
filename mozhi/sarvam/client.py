"""Sarvam AI client: realtime speech-to-text, Translate and streaming TTS.

The only module that knows Sarvam's API shapes (Architecture.md §4.2).
Async throughout: one httpx client keeps HTTP connections warm, and each
speech-to-text turn uses its own WebSocket session.

Phase 5 adds `chat()` (Sarvam's LLM, `POST /v1/chat/completions`, model
sarvam-105b) for the after-call summary. It is never used during a call.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
import websockets

log = logging.getLogger(__name__)

API_BASE = "https://api.sarvam.ai"
STT_WS_URL = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
AUTH_HEADER = "api-subscription-key"

LANG_CODES = {"en": "en-IN", "ta": "ta-IN", "hi": "hi-IN"}

STT_MODEL = "saaras:v4"
STT_RATE = 16000
STT_CHUNK_BYTES = 3200  # 100 ms of 16 kHz 16-bit mono; Sarvam wants < 500 ms per message
TRANSLATE_MODEL = "mayura:v1"
TRANSLATE_MODE = "modern-colloquial"
TRANSLATE_MAX_CHARS = 1000
TTS_MODEL = "bulbul:v4-flash"
TTS_RATE = 24000
TTS_MAX_CHARS = 3500

CHAT_MODEL = "sarvam-105b"
CHAT_TIMEOUT_S = 90.0

DEFAULT_VOICES = {"en": "shubh_enhi_ads", "ta": "vijay_ta_narration", "hi": "shubh_enhi_ads"}

# Rupees, from Sarvam's price list (Dec 2026)
PRICE_STT_PER_MIN = 0.49
PRICE_TRANSLATE_PER_1K = 2.0
PRICE_TTS_PER_1K = 2.0
PRICE_LLM_IN_PER_1M = 10.0  # sarvam-105b, introductory pricing to the end of 2026
PRICE_LLM_OUT_PER_1M = 25.0  # reasoning tokens are billed as output


class SarvamError(Exception):
    """A Sarvam call failed. `retryable` says whether trying again may help."""

    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class AuthError(SarvamError):
    """The API key was refused (HTTP 401/403, WebSocket 1003)."""


class CreditsError(SarvamError):
    """Sarvam credits are used up (HTTP 402)."""


def sarvam_code(lang: str) -> str:
    try:
        return LANG_CODES[lang]
    except KeyError:
        raise ValueError(f"unsupported language {lang!r}") from None


def error_for_status(status: int, body: str) -> SarvamError:
    snippet = body[:300]
    if status in (401, 403):
        return AuthError(f"API key refused ({status}): {snippet}", status)
    if status == 402:
        return CreditsError(f"Sarvam credits used up (402): {snippet}", status)
    if status == 429 or status >= 500:
        return SarvamError(f"Sarvam busy ({status}): {snippet}", status, retryable=True)
    return SarvamError(f"Sarvam request failed ({status}): {snippet}", status)


@dataclass
class Usage:
    """What this session has used, for the cost meter."""

    stt_seconds: float = 0.0
    translate_chars: int = 0
    tts_chars: int = 0
    llm_in_tokens: int = 0
    llm_out_tokens: int = 0

    def cost_inr(self) -> float:
        return (
            self.stt_seconds / 60 * PRICE_STT_PER_MIN
            + self.translate_chars / 1000 * PRICE_TRANSLATE_PER_1K
            + self.tts_chars / 1000 * PRICE_TTS_PER_1K
            + self.llm_in_tokens / 1e6 * PRICE_LLM_IN_PER_1M
            + self.llm_out_tokens / 1e6 * PRICE_LLM_OUT_PER_1M
        )

    def as_dict(self) -> dict:
        d = {
            "stt_seconds": round(self.stt_seconds, 1),
            "translate_chars": self.translate_chars,
            "tts_chars": self.tts_chars,
            "cost_inr": round(self.cost_inr(), 2),
        }
        if self.llm_in_tokens or self.llm_out_tokens:
            d["llm_in_tokens"] = self.llm_in_tokens
            d["llm_out_tokens"] = self.llm_out_tokens
        return d


# ---- request builders (pure, unit-tested) ----


def translate_body(
    text: str, source: str, target: str, mode: str = TRANSLATE_MODE, model: str = TRANSLATE_MODEL
) -> dict:
    return {
        "input": text,
        "source_language_code": sarvam_code(source),
        "target_language_code": sarvam_code(target),
        "model": model,
        "mode": mode,
        "numerals_format": "international",
    }


def tts_body(text: str, lang: str, speaker: str | None = None, sample_rate: int = TTS_RATE) -> dict:
    return {
        "text": text,
        "language_code": sarvam_code(lang),
        "model": TTS_MODEL,
        "speaker": speaker or DEFAULT_VOICES[lang],
        "output_audio_codec": "linear16",
        "speech_sample_rate": sample_rate,
    }


def stt_url(lang: str, mode: str, sample_rate: int = STT_RATE) -> str:
    if mode not in ("transcribe", "translate", "verbatim", "translit", "codemix"):
        raise ValueError(f"unknown STT mode {mode!r}")
    query = {
        "language_code": sarvam_code(lang),
        "model": STT_MODEL,
        "mode": mode,
        "endpointing": "manual",
        "encoding": "linear16",
        "sample_rate": sample_rate,
        "stream_type": "fast",
    }
    return f"{STT_WS_URL}?{urlencode(query)}"


def audio_messages(pcm: bytes, chunk_bytes: int = STT_CHUNK_BYTES) -> list[str]:
    """Split 16-bit PCM into `audio_input` messages of at most chunk_bytes."""
    chunk_bytes -= chunk_bytes % 2
    return [
        json.dumps(
            {"event": "audio_input", "audio": base64.b64encode(pcm[i : i + chunk_bytes]).decode()}
        )
        for i in range(0, len(pcm), chunk_bytes)
    ]


def split_text(text: str, limit: int) -> list[str]:
    """Split long text at sentence or word ends so each piece fits the API limit."""
    text = text.strip()
    pieces: list[str] = []
    while len(text) > limit:
        cut = max(text.rfind(p, 0, limit) for p in (". ", "? ", "! ", "। ", "\n"))
        if cut <= 0:
            cut = text.rfind(" ", 0, limit)
        cut = limit if cut <= 0 else cut + 1
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return pieces


def transcript_text(message: dict) -> str:
    """Text of a transcript event; Sarvam puts it at the top level or under `data`."""
    if isinstance(message.get("text"), str):
        return message["text"]
    data = message.get("data")
    if isinstance(data, dict):
        return str(data.get("transcript") or data.get("text") or "")
    return ""


# ---- client ----


class SarvamClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = API_BASE,
        timeout: float = 10.0,
        retries: int = 2,
    ):
        if not api_key:
            raise AuthError("no Sarvam API key")
        self._key = api_key
        self._base = base_url.rstrip("/")
        self._retries = retries
        self.usage = Usage()
        self._http = httpx.AsyncClient(
            headers={AUTH_HEADER: api_key},
            timeout=httpx.Timeout(timeout, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=120),
        )

    async def __aenter__(self) -> SarvamClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def warm_up(self) -> None:
        """Open the HTTPS connection ahead of the first turn (any response will do)."""
        try:
            await self._http.get(f"{self._base}/", timeout=5.0)
        except httpx.HTTPError as exc:
            log.debug("warm-up request failed: %s", exc)

    async def probe(self, timeout: float = 2.0) -> bool:
        """Is Sarvam reachable? A free request; any answer below 500 counts as up."""
        try:
            r = await self._http.get(f"{self._base}/", timeout=timeout)
            return r.status_code < 500
        except httpx.HTTPError:
            return False

    async def check_key(self) -> None:
        """Raise AuthError (or CreditsError) if Sarvam refuses the key.

        Translates "Hi" (2 characters, about ₹0.004). Opening an STT socket is
        free but doesn't check the key: a wrong key is only refused later.
        """
        await self.translate("Hi", "en", "hi")

    async def stt_reachable(self, lang: str = "en") -> None:
        """Open and close a speech-to-text socket (free); raises if it can't connect."""
        session = self.stt_session(lang, "transcribe")
        try:
            await session.open()
        finally:
            await session.close()

    async def _post_json(self, path: str, body: dict, timeout: float | None = None) -> dict:
        for attempt in range(self._retries + 1):
            try:
                kwargs = {"timeout": timeout} if timeout else {}
                r = await self._http.post(f"{self._base}{path}", json=body, **kwargs)
                if r.status_code == 200:
                    return r.json()
                err = error_for_status(r.status_code, r.text)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                err = SarvamError(f"network error on {path}: {exc!r}", retryable=True)
            if not err.retryable or attempt == self._retries:
                raise err
            delay = 0.3 * (2**attempt)
            log.warning("%s; retrying in %.1f s", err, delay)
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def translate(
        self,
        text: str,
        source: str,
        target: str,
        mode: str = TRANSLATE_MODE,
        model: str = TRANSLATE_MODEL,
    ) -> str:
        text = text.strip()
        if not text or source == target:
            return text
        out = []
        for piece in split_text(text, TRANSLATE_MAX_CHARS):
            data = await self._post_json(
                "/translate", translate_body(piece, source, target, mode, model)
            )
            self.usage.translate_chars += len(piece)
            out.append(str(data.get("translated_text", "")).strip())
        return " ".join(p for p in out if p)

    async def chat(
        self,
        messages: list[dict],
        *,
        model: str = CHAT_MODEL,
        json_mode: bool = False,
        max_tokens: int = 4096,
        reasoning_effort: str | None = "low",
        temperature: float = 0.3,
        timeout: float = CHAT_TIMEOUT_S,
    ) -> str:
        """One chat completion; returns the reply text (reasoning is not included)."""
        body: dict = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "reasoning_effort": reasoning_effort,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = await self._post_json("/v1/chat/completions", body, timeout=timeout)
        usage = data.get("usage") or {}
        self.usage.llm_in_tokens += int(usage.get("prompt_tokens") or 0)
        self.usage.llm_out_tokens += int(usage.get("completion_tokens") or 0)
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError):
            raise SarvamError(f"unexpected chat reply: {json.dumps(data)[:300]}") from None
        if choice.get("finish_reason") == "length" and not content.strip():
            raise SarvamError("the summary ran out of room (max_tokens)", retryable=True)
        return content

    async def tts_stream(
        self, text: str, lang: str, speaker: str | None = None, sample_rate: int = TTS_RATE
    ) -> AsyncIterator[bytes]:
        """Raw 16-bit mono PCM at sample_rate, yielded as it arrives."""
        carry = b""
        for piece in split_text(text, TTS_MAX_CHARS):
            body = tts_body(piece, lang, speaker, sample_rate)
            for attempt in range(self._retries + 1):
                sent_any = False
                try:
                    async with self._http.stream(
                        "POST", f"{self._base}/text-to-speech/stream", json=body
                    ) as r:
                        if r.status_code != 200:
                            raise error_for_status(
                                r.status_code, (await r.aread()).decode("utf-8", "replace")
                            )
                        self.usage.tts_chars += len(piece)
                        async for chunk in r.aiter_bytes():
                            data = carry + chunk
                            cut = len(data) - len(data) % 2  # keep whole samples
                            carry = data[cut:]
                            if cut:
                                sent_any = True
                                yield data[:cut]
                    break
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    err: SarvamError = SarvamError(f"TTS network error: {exc!r}", retryable=True)
                except SarvamError as exc:
                    err = exc
                # Retry only if nothing was played yet; a half-spoken sentence must not repeat.
                if sent_any or not err.retryable or attempt == self._retries:
                    raise err
                await asyncio.sleep(0.3 * (2**attempt))

    def stt_session(
        self,
        lang: str,
        mode: str = "transcribe",
        on_partial: Callable[[str], None] | None = None,
    ) -> SttSession:
        return SttSession(self._key, lang, mode, self.usage, on_partial)


class SttSession:
    """One speech-to-text turn over Sarvam's realtime WebSocket, manual endpointing.

    open() -> speech_start() -> send_audio(...) many times -> finish() returns the
    final text -> close(). Audio sent before the socket is open is kept and sent
    once it connects, so the turn's first words are never lost.
    """

    def __init__(
        self,
        api_key: str,
        lang: str,
        mode: str,
        usage: Usage,
        on_partial: Callable[[str], None] | None = None,
    ):
        self.lang, self.mode = lang, mode
        self._url = stt_url(lang, mode)
        self._key = api_key
        self._usage = usage
        self._on_partial = on_partial
        self._ws = None
        self._reader: asyncio.Task | None = None
        self._finals: list[str] = []
        self._final_event = asyncio.Event()
        self._error: SarvamError | None = None
        self._send_lock = asyncio.Lock()
        self.connect_ms: float | None = None
        self.last_partial = ""

    async def open(self, timeout: float = 5.0) -> None:
        t0 = time.perf_counter()
        try:
            self._ws = await asyncio.wait_for(
                websockets.connect(
                    self._url, additional_headers={AUTH_HEADER: self._key}, max_size=None
                ),
                timeout,
            )
        except websockets.InvalidStatus as exc:
            status = exc.response.status_code
            raise error_for_status(
                status, exc.response.body.decode("utf-8", "replace") if exc.response.body else ""
            ) from None
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            raise SarvamError(f"STT connect failed: {exc!r}", retryable=True) from None
        self.connect_ms = (time.perf_counter() - t0) * 1000
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                event = msg.get("event") or msg.get("type")
                if event == "transcript.partial":
                    self.last_partial = transcript_text(msg)
                    if self._on_partial and self.last_partial:
                        self._on_partial(self.last_partial)
                elif event == "transcript.final":
                    self._finals.append(transcript_text(msg))
                    self._final_event.set()
                elif event == "error":
                    self._error = SarvamError(f"STT error: {json.dumps(msg)[:300]}")
                    self._final_event.set()
        except websockets.ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd else None
            if code == 1003:
                self._error = AuthError(
                    "STT refused the key or the rate limit was hit (1003)", code
                )
            elif code not in (1000, None):
                self._error = SarvamError(f"STT socket closed ({code})", code, retryable=True)
        finally:
            self._final_event.set()

    async def _send(self, message: str) -> None:
        if self._ws is None:
            raise SarvamError("STT session not open")
        async with self._send_lock:
            try:
                await self._ws.send(message)
            except websockets.ConnectionClosed as exc:
                raise SarvamError(
                    f"STT socket closed while sending: {exc!r}", retryable=True
                ) from None

    async def speech_start(self) -> None:
        await self._send(json.dumps({"event": "speech_start"}))

    async def send_audio(self, pcm16: bytes) -> None:
        self._usage.stt_seconds += len(pcm16) / 2 / STT_RATE
        for message in audio_messages(pcm16):
            await self._send(message)

    async def finish(self, timeout: float = 5.0) -> str:
        """Mark the end of speech and wait for the final transcript."""
        await self._send(json.dumps({"event": "speech_end"}))
        try:
            await asyncio.wait_for(self._final_event.wait(), timeout)
        except TimeoutError:
            if self.last_partial:
                log.warning("STT final timed out; using the last partial")
                return self.last_partial
            raise SarvamError("STT final timed out", retryable=True) from None
        if self._error and not self._finals:
            raise self._error
        return " ".join(t.strip() for t in self._finals if t.strip())

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._send(json.dumps({"event": "end"}))
            except Exception:  # noqa: BLE001 - closing anyway
                pass
            await self._ws.close()
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def __aenter__(self) -> SttSession:
        await self.open()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()
