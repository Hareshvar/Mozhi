"""Glossary: words kept exactly as they are (F10, Architecture.md §6.1).

A saved list (glossary.json, applied to every call) plus the words added for one
call on the Before the call screen. Each term can have:

- **say it as**: a spelling for the voice, if Bulbul mispronounces the term;
- **heard as**: other spellings speech-to-text writes it as ("எஸ்கேயு" for
  "SKU"), so the term is still matched (Edge-cases CON-08).

Before translation each term is swapped for a placeholder the translator
leaves alone, and swapped back after. Matching is case-insensitive, on whole
words, longest term first. Placeholders look like product codes ("XQ1"): in a
live test (21 Dec 2026, en->ta, en->hi, ta->hi, hi->ta) these survived 4 of 4,
while "⟦G1⟧" made the Tamil worse and "[[1]]" was dropped once.

If a placeholder goes missing, the sentence is translated again without them
and the turn is flagged (CON-09).

Directions into English skip the translate step (speech goes straight to
English), so there the glossary fixes spelling instead: any heard-as spelling
or different capitalisation becomes the term as written.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field

from mozhi import config

log = logging.getLogger(__name__)

TOKEN_PREFIX = "XQ"
_TOKEN_RE = re.compile(rf"{TOKEN_PREFIX}(\d+)", re.IGNORECASE)
_WORDISH = r"A-Za-z0-9\u0B80-\u0BFF\u0900-\u097F"
MAX_TERMS = 200


@dataclass
class Term:
    term: str
    say_as: str = ""
    heard_as: list[str] = field(default_factory=list)

    @classmethod
    def from_any(cls, item) -> Term | None:
        if isinstance(item, str):
            item = {"term": item}
        if not isinstance(item, dict):
            return None
        term = str(item.get("term", "")).strip()
        if not term:
            return None
        heard = item.get("heard_as") or []
        if isinstance(heard, str):
            heard = [h for h in re.split(r"[,;]", heard)]
        return cls(
            term=term[:60],
            say_as=str(item.get("say_as") or "").strip()[:60],
            heard_as=[h.strip()[:60] for h in heard if str(h).strip()][:10],
        )

    def as_dict(self) -> dict:
        return {"term": self.term, "say_as": self.say_as, "heard_as": list(self.heard_as)}


_VIRAMA = "\u0bcd"
_TA_VOWEL_SIGN = "[\u0bbe-\u0bcc\u0bd7]"
_SUFFIX = re.compile(r"[\u0B80-\u0BFF\u0900-\u097F]+")
_MARK = re.compile(r"^[\u0bbe-\u0bcd\u0bd7\u093e-\u094d\u0901-\u0903]+")


def _pattern(variant: str) -> str:
    """A whole-word pattern; a non-Latin word may carry a case ending after it."""
    left = rf"(?<![{_WORDISH}])"
    right = rf"(?![{_WORDISH}])" if variant[-1:].isascii() else ""
    body = r"\s+".join(re.escape(p) for p in variant.split())
    if variant.endswith(_VIRAMA):
        # "கோயம்புத்தூர்" + "உக்கு" is written "கோயம்புத்தூருக்கு": the vowel sign
        # takes the virama's place.
        body = body[: -len(_VIRAMA)] + f"(?:{_VIRAMA}|(?={_TA_VOWEL_SIGN}))"
    return f"{left}{body}{right}"


def _key(text: str) -> str:
    return " ".join(text.split()).casefold()


class Glossary:
    def __init__(self, terms: list[Term] | None = None):
        seen: dict[str, Term] = {}
        for t in terms or []:
            key = t.term.casefold()
            if key in seen:  # the per-call word adds to a saved one, never duplicates it
                old = seen[key]
                old.say_as = old.say_as or t.say_as
                old.heard_as = list(dict.fromkeys([*old.heard_as, *t.heard_as]))
            else:
                seen[key] = Term(t.term, t.say_as, list(t.heard_as))
        self.terms = list(seen.values())[:MAX_TERMS]
        self._variant_to_term: dict[str, Term] = {}
        variants: list[str] = []
        for t in self.terms:
            for v in [t.term, *t.heard_as]:
                key = _key(v)
                if key and key not in self._variant_to_term:
                    self._variant_to_term[key] = t
                    variants.append(v)
        variants.sort(key=len, reverse=True)  # longest first
        self._re = (
            re.compile("|".join(_pattern(v) for v in variants), re.IGNORECASE) if variants else None
        )
        say = [t for t in self.terms if t.say_as]
        say.sort(key=lambda t: len(t.term), reverse=True)
        self._say = [(re.compile(_pattern(t.term), re.IGNORECASE), t.say_as) for t in say]

    def __bool__(self) -> bool:
        return bool(self.terms)

    def __len__(self) -> int:
        return len(self.terms)

    @classmethod
    def build(cls, saved: list | None = None, per_call: list | None = None) -> Glossary:
        terms = [t for item in [*(saved or []), *(per_call or [])] if (t := Term.from_any(item))]
        return cls(terms)

    def _term_for(self, matched: str) -> Term:
        key = _key(matched)
        return self._variant_to_term.get(key) or self._variant_to_term[key + _VIRAMA]

    def _sub(self, text: str, repl) -> str:
        """Replace each term; a Tamil/Hindi case ending stays, after a hyphen.

        "கோயம்புத்தூருக்கு" -> "XQ1-க்கு" (or "Coimbatore-க்கு"): the form the
        translator and readers handle for an English word with a Tamil ending.
        """
        out, pos = [], 0
        for m in self._re.finditer(text):
            if m.start() < pos:
                continue
            out.append(text[pos : m.start()])
            out.append(repl(m.group(0)))
            pos = m.end()
            if not m.group(0)[-1:].isascii():
                sfx = _SUFFIX.match(text, pos)
                if sfx:
                    ending = _MARK.sub("", sfx.group(0))
                    out.append(f"-{ending}" if ending else "")
                    pos = sfx.end()
        out.append(text[pos:])
        return "".join(out)

    def protect(self, text: str) -> tuple[str, dict[str, str]]:
        """Swap each term for a placeholder: ("XQ1 shipment", {"XQ1": "Coimbatore"})."""
        if self._re is None or not text:
            return text, {}
        mapping: dict[str, str] = {}
        by_term: dict[str, str] = {}
        n = 1
        while f"{TOKEN_PREFIX}{n}".casefold() in text.casefold():
            n += 1  # never reuse a code that is already in the sentence

        def swap(matched: str) -> str:
            nonlocal n
            term = self._term_for(matched).term
            if term not in by_term:
                token = f"{TOKEN_PREFIX}{n}"
                n += 1
                by_term[term] = token
                mapping[token] = term
            return by_term[term]

        return self._sub(text, swap), mapping

    def restore(self, text: str, mapping: dict[str, str]) -> tuple[str, list[str]]:
        """Swap placeholders back; also returns the terms whose placeholder went missing."""
        if not mapping:
            return text, []
        found: set[str] = set()

        def back(m: re.Match) -> str:
            token = f"{TOKEN_PREFIX}{m.group(1)}"
            if token in mapping:
                found.add(token)
                return mapping[token]
            return m.group(0)

        out = _TOKEN_RE.sub(back, text)
        missing = [term for token, term in mapping.items() if token not in found]
        return out, missing

    def canonical(self, text: str) -> str:
        """Every spelling of a term written as the term itself (directions into English)."""
        if self._re is None or not text:
            return text
        return self._sub(text, lambda matched: self._term_for(matched).term)

    def for_speech(self, text: str) -> str:
        """Terms with a "say it as" spelling, swapped for the voice only."""
        for pattern, say in self._say:
            text = pattern.sub(say, text)
        return text

    def terms_in(self, text: str) -> list[str]:
        """The terms that appear in `text` (any spelling), in order, once each."""
        if self._re is None or not text:
            return []
        found = [self._term_for(m.group(0)).term for m in self._re.finditer(text)]
        return list(dict.fromkeys(found))

    def contains_all(self, text: str, terms: list[str]) -> list[str]:
        """Which of `terms` are not in `text` (whole words, any case)."""
        return [t for t in terms if not re.search(_pattern(t), text, re.IGNORECASE)]


# ---- the saved list (glossary.json) ----


def load_saved() -> list[dict]:
    path = config.glossary_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("could not read the glossary (%s)", exc)
        return []
    items = data.get("terms", []) if isinstance(data, dict) else data
    return [t.as_dict() for item in items if (t := Term.from_any(item))]


def save_saved(items: list) -> list[dict]:
    terms = Glossary.build(items).terms
    data = {"version": 1, "terms": [t.as_dict() for t in terms]}
    path = config.glossary_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return data["terms"]
