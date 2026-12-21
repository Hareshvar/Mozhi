"""After-call summary (F12, Architecture.md §6.6).

When a call ends, its transcript goes to an LLM (Sarvam's sarvam-105b by
default) and comes back as JSON:

    {"decisions":    [{"text": ..., "text_other": ...}],
     "numbers":      [{"label": ..., "label_other": ..., "value": ..., "confirmed": ...}],
     "action_items": [{"text": ..., "text_other": ..., "owner": "host|other|<name>",
                       "due": "YYYY-MM-DD" or ""}]}

`text` is in the host's language and `text_other` in the other person's.

- The reply is checked and cleaned; a reply that isn't valid JSON is asked for
  once more, then the summary fails (the transcript is still saved, and the
  screen offers "Try again", LIFE-07).
- Every number in the summary is checked against the numbers actually heard on
  the call. One that wasn't heard is flagged, never silently replaced.
  "Confirmed" comes from the read-back on the call (Correct, or their yes),
  not from the LLM. Numbers the host never confirmed are listed as such (NUM-07).
- Long calls are summarised in parts and the parts merged (LIFE-06).
- `SummaryProvider` is the interface: Sarvam by default; another provider
  (e.g. Groq) only needs `complete(system, user) -> str`.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from typing import Protocol

from mozhi.engine.routing import LANGUAGE_NAMES
from mozhi.features.numbers import Value, cross_check, extract, same

log = logging.getLogger(__name__)

CHUNK_CHARS = 24000  # transcript text per LLM request; longer calls are split
MAX_ITEMS = 20


class SummaryError(Exception):
    pass


class SummaryProvider(Protocol):
    name: str

    async def complete(self, system: str, user: str) -> str: ...


class SarvamSummary:
    name = "sarvam-105b"

    def __init__(self, client):
        self.client = client

    async def complete(self, system: str, user: str) -> str:
        return await self.client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=True,
            max_tokens=6000,
            reasoning_effort="low",
            temperature=0.2,
        )

    async def translate(self, text: str, source: str, target: str) -> str:
        return await self.client.translate(text, source, target)


# ---- the prompt ----

SYSTEM = (
    "You write short, accurate after-call notes for business calls (supply chain, "
    "warehouse, construction and vendor calls) between two people who speak different "
    "languages through a live translator. You only use what is in the transcript. You "
    "never invent decisions, numbers, owners or dates. You reply with one JSON object "
    "and nothing else."
)


def _lang(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)


def transcript_lines(call: dict) -> list[str]:
    lines = []
    for t in call.get("turns", []):
        if t.get("announcement") or not (t.get("source") or t.get("target")):
            continue
        who = "HOST" if t.get("speaker") == "you" else "OTHER"
        line = f"[{t.get('time', '')}] {who} ({_lang(t.get('source_lang', ''))}): {t.get('source') or '…'}"
        if t.get("target"):
            line += f"\n    heard as ({_lang(t.get('target_lang', ''))}): {t['target']}"
        if t.get("dropped") == "offline":
            line += "\n    (heard untranslated: the translator was offline)"
        elif t.get("dropped") == "paused":
            line += "\n    (not sent: the host had paused translation)"
        rb = t.get("readback") or {}
        if rb.get("state") == "confirmed" and rb.get("values"):
            line += f"\n    [numbers confirmed on the call: {', '.join(rb['values'])}]"
        for m in (t.get("numbers") or {}).get("mismatch", []):
            line += f"\n    [warning: the translation changed a number: said {m.get('source')}, translated {m.get('target')}]"
        lines.append(line)
    return lines


def build_prompt(call: dict, lines: list[str], part: tuple[int, int] = (1, 1)) -> str:
    started = call.get("started") or ""
    try:
        day = datetime.fromisoformat(started).date()
    except ValueError:
        day = date.today()
    host, other = call.get("you_speak", "en"), call.get("they_speak", "ta")
    part_note = f"This is part {part[0]} of {part[1]} of a long call.\n" if part[1] > 1 else ""
    return f"""Call date: {day:%A, %d %B %Y}. The HOST speaks {_lang(host)}. The OTHER person speaks {_lang(other)}.
{part_note}
Transcript (each turn: what was said, then how the other side heard it):
{chr(10).join(lines)}

Write the call notes as JSON with exactly these keys:
{{
  "decisions": [{{"text": "...", "text_other": "..."}}],
  "numbers": [{{"label": "...", "label_other": "...", "value": "...", "confirmed": false}}],
  "action_items": [{{"text": "...", "text_other": "...", "owner": "host", "due": "YYYY-MM-DD", "when_said": "..."}}]
}}

Rules:
- "decisions": what the two people agreed or decided. One short sentence each.
- "numbers": every quantity, price, percentage, date or deadline that was agreed or that matters. "label" says what it is (e.g. "Units to dispatch"); "value" is the number with digits, Indian grouping, the ₹ sign and English unit words, in every language (e.g. "1,200 units", "₹5,82,000", "200 kg", "₹172 per kg", "Fri, 25 Dec"); never write the unit in Tamil or Hindi script. When a price or quantity was changed during the call, give only the final agreed one, and leave out totals worked out from an earlier price. Don't work out new totals yourself. Set "confirmed" to true only if the transcript says the number was confirmed.
- "action_items": every promise or task, by either person: who does what, and by when. Include the other person's promises ("I'll send the invoice tomorrow") as well as the host's. "owner" is "host", "other", or a person's name if one was said; when one person asks the other to do something ("please pay the advance by this evening"), the owner is the person who was asked. Write each one as a short task ("Send the invoice"), not a quote of what was said. "due" is a date as YYYY-MM-DD: work it out from the call date for "today", "tomorrow", "this evening" or "Friday"; use "" only if no time was said. "when_said" is the deadline in plain English words as it was said ("tomorrow", "this evening", "Friday", "21 December"), or "".
- "text" and "label" are in {_lang(host)}; "text_other" and "label_other" say exactly the same thing in {_lang(other)} (a translation of "text", never a line copied from the transcript), written naturally for a {_lang(other)} speaker. Keep English trade words (units, invoice, dock) as people say them. Write numbers with digits in every language.
- Use empty lists when there is nothing. Don't repeat the same item. Ignore greetings and small talk."""


# ---- parsing and checking the reply ----


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:400]


def parse_summary(raw: str) -> dict:
    """The LLM's reply as a clean summary dict; raises SummaryError if unusable."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise SummaryError("the summary reply had no JSON object")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise SummaryError(f"the summary reply wasn't valid JSON: {exc}") from None
    if not isinstance(data, dict) or not any(
        k in data for k in ("decisions", "numbers", "action_items")
    ):
        raise SummaryError("the summary reply had none of the expected keys")

    def items(key: str) -> list[dict]:
        value = data.get(key) or []
        return (
            [x for x in value if isinstance(x, dict)][:MAX_ITEMS] if isinstance(value, list) else []
        )

    decisions = [
        {"text": _clean(d.get("text")), "text_other": _clean(d.get("text_other"))}
        for d in items("decisions")
        if _clean(d.get("text")) or _clean(d.get("text_other"))
    ]
    numbers = [
        {
            "label": _clean(n.get("label")),
            "label_other": _clean(n.get("label_other")),
            "value": _clean(n.get("value")),
            "confirmed": False,
        }
        for n in items("numbers")
        if _clean(n.get("value"))
    ]
    actions = []
    for a in items("action_items"):
        if not (_clean(a.get("text")) or _clean(a.get("text_other"))):
            continue
        due = _clean(a.get("due"))
        if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
            due = ""
        actions.append(
            {
                "text": _clean(a.get("text")),
                "text_other": _clean(a.get("text_other")),
                "owner": _clean(a.get("owner")) or "",
                "due": due,
                "when_said": _clean(a.get("when_said"))[:60],
            }
        )
    return {"decisions": decisions, "numbers": numbers, "action_items": actions}


def _call_values(call: dict, day: date) -> tuple[list[Value], list[Value]]:
    """(every value heard on the call, the ones confirmed by read-back)."""
    heard: list[Value] = []
    confirmed: list[Value] = []
    for t in call.get("turns", []):
        if t.get("announcement"):
            continue
        vals = extract(t.get("source", ""), t.get("source_lang", "en"), day) + extract(
            t.get("target", ""), t.get("target_lang", "en"), day
        )
        heard += vals
        if (t.get("readback") or {}).get("state") == "confirmed":
            confirmed += vals
    return heard, confirmed


def check_numbers(summary: dict, call: dict) -> dict:
    """Flag summary numbers nobody said; take "confirmed" from the call, not the LLM."""
    try:
        day = datetime.fromisoformat(call.get("started", "")).date()
    except ValueError:
        day = date.today()
    heard, confirmed = _call_values(call, day)
    host = call.get("you_speak", "en")
    for item in summary.get("numbers", []):
        vals = extract(item["value"], host, day) or extract(item["value"], "en", day)
        item["confirmed"] = bool(vals) and all(any(same(v, c) for c in confirmed) for v in vals)
        missing = [v.display for v in vals if not any(same(v, h) for h in heard)]
        item["check"] = bool(missing)
        if missing:
            item["note"] = f"Not heard on the call: {', '.join(missing)}. Check it."
    # Numbers read back on the call are never left out: the confirmed ones as
    # confirmed, the others listed as said but not confirmed (NUM-07).
    other = call.get("they_speak", "ta")
    listed = [
        v
        for item in summary.get("numbers", [])
        for v in (extract(item["value"], host, day) or extract(item["value"], "en", day))
    ]
    for t in call.get("turns", []):
        rb = t.get("readback") or {}
        state = rb.get("state")
        if state not in ("confirmed", "not_confirmed"):
            continue
        key = "confirmed_on_call" if state == "confirmed" else "not_confirmed"
        for display in rb.get("values", []):
            vals = extract(display, "en", day)
            if vals and all(any(same(v, x) for x in listed) for v in vals):
                continue
            summary["numbers"].append(
                {
                    "label": WORDS.get(host, WORDS["en"])[key],
                    "label_other": WORDS.get(other, WORDS["en"])[key],
                    "value": display,
                    "confirmed": state == "confirmed",
                    "check": False,
                    "from_readback": True,
                }  # fmt: skip
            )
            listed += vals
    return summary


def resolve_dues(summary: dict, day: date) -> dict:
    """Dates for "tomorrow" or "this evening" worked out here, not by the LLM.

    A due date that can't be right (before the call, or over a year away) is
    replaced by the one from the words said, or dropped.
    """
    for a in summary.get("action_items", []):
        due = a.get("due", "")
        try:
            ok = due and -1 <= (date.fromisoformat(due) - day).days <= 400
        except ValueError:
            ok = False
        if ok:
            continue
        dates = [v for v in extract(a.get("when_said", ""), "en", day) if v.kind == "date"]
        a["due"] = dates[0].value if dates else ""
    return summary


LANGUAGE_REMINDER = (
    '\n\nCheck the languages before you answer: every "text" and "label" in {host}, '
    'every "text_other" and "label_other" in {other}.'
)
_SCRIPTS = {"ta": re.compile(r"[\u0B80-\u0BFF]"), "hi": re.compile(r"[\u0900-\u097F]"),
            "en": re.compile(r"[A-Za-z]")}  # fmt: skip


def _script(text: str) -> str:
    """The language a text is mostly written in, by its letters ("" if no letters)."""
    counts = {lang: len(rx.findall(text or "")) for lang, rx in _SCRIPTS.items()}
    lang, n = max(counts.items(), key=lambda x: x[1])
    return lang if n else ""


def _fits(text: str, lang: str) -> bool:
    """Is `text` written in `lang`? Tamil and Hindi may carry English trade words
    ("Invoice-அ அனுப்புங்க" is good Tamil) but need their own script, and never
    the other Indian script."""
    if not text or not _script(text):
        return True
    counts = {k: len(rx.findall(text)) for k, rx in _SCRIPTS.items()}
    if lang == "en":
        return counts["en"] >= counts["ta"] + counts["hi"]
    other_indic = "hi" if lang == "ta" else "ta"
    return counts[lang] > 0 and counts[other_indic] == 0


_PAIRS = [("decisions", "text"), ("numbers", "label"), ("action_items", "text")]


def fix_languages(summary: dict, host: str, other: str) -> int:
    """Swap fields the LLM wrote in each other's language; return how many are still wrong."""
    wrong = 0
    for key, field in _PAIRS:
        for item in summary.get(key, []):
            a, b = item.get(field, ""), item.get(f"{field}_other", "")
            if not (_fits(a, host) and _fits(b, other)) and _fits(a, other) and _fits(b, host):
                item[field], item[f"{field}_other"] = b, a
                a, b = b, a
            wrong += not _fits(a, host)
            wrong += not _fits(b, other)
    return wrong


async def repair_languages(provider, summary: dict, host: str, other: str, day: date) -> int:
    """Last resort: Sarvam Translate redoes fields still in the wrong language.

    It translates from the field's pair when that one is right, else from the
    field itself, and only keeps a result in the right language with every
    number unchanged. Returns how many fields were fixed.
    """
    translate = getattr(provider, "translate", None)
    if translate is None:
        return 0
    fixed = 0
    for key, field in _PAIRS:
        for item in summary.get(key, []):
            for name, want, pair, pair_lang in (
                (field, host, f"{field}_other", other),
                (f"{field}_other", other, field, host),
            ):
                text = item.get(name, "")
                if not text or _fits(text, want):
                    continue
                sources = []
                if item.get(pair) and _fits(item[pair], pair_lang):
                    sources.append((item[pair], pair_lang))
                if _script(text) and _script(text) != want:
                    sources.append((text, _script(text)))
                for source, src_lang in sources:
                    try:
                        out = await translate(source, src_lang, want)
                    except Exception as exc:  # noqa: BLE001 - keep the LLM's text
                        log.warning("summary repair failed: %s", exc)
                        continue
                    if _fits(out, want) and not cross_check(
                        extract(source, src_lang, day), extract(out, want, day)
                    ):
                        item[name] = _clean(out)
                        fixed += 1
                        break
    return fixed


def is_empty(summary: dict) -> bool:
    return not (summary.get("decisions") or summary.get("numbers") or summary.get("action_items"))


# ---- running it ----


def _chunks(lines: list[str], limit: int = CHUNK_CHARS) -> list[list[str]]:
    out: list[list[str]] = [[]]
    size = 0
    for line in lines:
        if size + len(line) > limit and out[-1]:
            out.append([])
            size = 0
        out[-1].append(line)
        size += len(line) + 1
    return out


def _merge(parts: list[dict]) -> dict:
    merged = {"decisions": [], "numbers": [], "action_items": []}
    for p in parts:
        for key in merged:
            for item in p.get(key, []):
                sig = (item.get("text") or item.get("value") or "").casefold()
                if not any(
                    (x.get("text") or x.get("value") or "").casefold() == sig for x in merged[key]
                ):
                    merged[key].append(item)
    return merged


async def summarize_call(provider: SummaryProvider, call: dict) -> dict:
    """The checked summary for a call (raises SummaryError after one retry)."""
    lines = transcript_lines(call)
    if not lines:
        return {"decisions": [], "numbers": [], "action_items": [], "provider": provider.name,
                "created": datetime.now().isoformat(timespec="seconds")}  # fmt: skip
    chunks = _chunks(lines)
    host, other = call.get("you_speak", "en"), call.get("they_speak", "ta")
    parts = []
    for i, chunk in enumerate(chunks, 1):
        user = build_prompt(call, chunk, (i, len(chunks)))
        best: tuple[int, dict] | None = None
        last_error: Exception | None = None
        for attempt in range(2):
            ask = (
                user
                if attempt == 0
                else user + LANGUAGE_REMINDER.format(host=_lang(host), other=_lang(other))
            )
            try:
                part = parse_summary(await provider.complete(SYSTEM, ask))
            except SummaryError as exc:
                last_error = exc
                log.warning("summary part %d: %s; asking again", i, exc)
                continue
            wrong = fix_languages(part, host, other) + (100 if is_empty(part) else 0)
            if best is None or wrong < best[0]:
                best = (wrong, part)
            if not wrong:
                break
            log.warning("summary part %d: %d fields in the wrong language; asking again", i, wrong)
        if best is None:
            raise SummaryError(str(last_error))
        if best[0]:
            try:
                day = datetime.fromisoformat(call.get("started", "")).date()
            except ValueError:
                day = date.today()
            await repair_languages(provider, best[1], host, other, day)
        parts.append(best[1])
    summary = check_numbers(_merge(parts), call)
    try:
        resolve_dues(summary, datetime.fromisoformat(call.get("started", "")).date())
    except ValueError:
        pass
    summary["provider"] = provider.name
    summary["created"] = datetime.now().isoformat(timespec="seconds")
    return summary


# ---- sharing ----

WORDS = {
    "en": {"title": "Call summary", "decisions": "Decisions", "numbers": "Numbers",
           "actions": "Action items", "owner": "Owner", "due": "Due", "confirmed": "confirmed",
           "check": "check", "empty": "No decisions or action items were recorded.",
           "host": "Me", "other": "You", "confirmed_on_call": "Confirmed on the call",
           "not_confirmed": "Said on the call, not confirmed"},
    "ta": {"title": "அழைப்பின் சுருக்கம்", "decisions": "முடிவுகள்", "numbers": "எண்கள்",
           "actions": "செய்ய வேண்டியவை", "owner": "பொறுப்பு", "due": "கடைசி தேதி",
           "confirmed": "உறுதி செய்யப்பட்டது", "check": "சரிபார்க்கவும்",
           "empty": "முடிவுகளோ செய்ய வேண்டியவையோ எதுவும் பதிவாகவில்லை.",
           "host": "நான்", "other": "நீங்கள்",
           "confirmed_on_call": "அழைப்பில் உறுதி செய்யப்பட்டது",
           "not_confirmed": "அழைப்பில் சொன்னது, உறுதி செய்யப்படவில்லை"},
    "hi": {"title": "कॉल का सारांश", "decisions": "फ़ैसले", "numbers": "संख्याएँ",
           "actions": "करने वाले काम", "owner": "ज़िम्मेदार", "due": "तारीख", "confirmed": "पक्का",
           "check": "जाँच लें", "empty": "कोई फ़ैसला या काम दर्ज नहीं हुआ।",
           "host": "मैं", "other": "आप", "confirmed_on_call": "कॉल पर पक्का किया",
           "not_confirmed": "कॉल पर कहा गया, पक्का नहीं"},
}  # fmt: skip


def _due(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%a, %d %b").replace(" 0", " ")
    except ValueError:
        return iso


def _section(summary: dict, lang: str, other: bool) -> list[str]:
    w = WORDS.get(lang, WORDS["en"])
    pick = (
        (lambda d, k: d.get(f"{k}_other") or d.get(k, "")) if other else (lambda d, k: d.get(k, ""))
    )
    out: list[str] = []
    if is_empty(summary):
        return [w["empty"]]
    if summary["decisions"]:
        out.append(f"*{w['decisions']}*")
        out += [f"• {pick(d, 'text')}" for d in summary["decisions"]]
    if summary["numbers"]:
        out.append(f"*{w['numbers']}*")
        for n in summary["numbers"]:
            label = pick(n, "label")
            mark = (
                f" ✓ {w['confirmed']}"
                if n.get("confirmed")
                else (f" ⚠ {w['check']}" if n.get("check") else "")
            )
            out.append(f"• {label + ': ' if label else ''}{n['value']}{mark}")
    if summary["action_items"]:
        out.append(f"*{w['actions']}*")
        for a in summary["action_items"]:
            owner = {"host": w["host"], "other": w["other"]}.get(
                a.get("owner", ""), a.get("owner", "")
            )
            extra = ", ".join(
                x
                for x in (
                    owner and f"{w['owner']}: {owner}",
                    a.get("due") and f"{w['due']}: {_due(a['due'])}",
                )
                if x
            )
            out.append(f"• {pick(a, 'text')}" + (f" ({extra})" if extra else ""))
    return out


def whatsapp_text(summary: dict, call: dict) -> str:
    """Plain text with *bold* headings: the host's language first, then the other's."""
    host, other = call.get("you_speak", "en"), call.get("they_speak", "ta")
    try:
        day = datetime.fromisoformat(call.get("started", "")).strftime("%d %b %Y").lstrip("0")
    except ValueError:
        day = ""
    lines = [f"*{WORDS.get(host, WORDS['en'])['title']}* · {day}", *_section(summary, host, False)]
    lines += [
        "",
        f"*{WORDS.get(other, WORDS['en'])['title']}* · {day}",
        *_section(summary, other, True),
    ]
    return "\n".join(lines).strip() + "\n"


def summary_markdown(summary: dict, call: dict) -> str:
    """The summary as Markdown, for the exported transcript."""
    text = whatsapp_text(summary, call)
    md = re.sub(r"^\*(.+?)\* · (.*)$", r"## \1 · \2", text, flags=re.M)  # language titles
    return re.sub(r"^\*(.+)\*$", r"### \1", md, flags=re.M)  # sections
