"""Number read-back during a call (F11, Architecture.md §6.2, Edge-cases §7).

- **Numbers the other person says:** a card for the host, "Did they say
  1,200 units?", with *Correct* and *Repeat*. Repeat speaks a request into the
  call in their language, at most twice per card (NUM-08). A card that is
  ignored stays "not confirmed" (NUM-07). Several numbers in one turn make one
  card (NUM-04). A number the translation changed always gets a card (NUM-03).
- **Numbers the host says:** a short question is added to the translated
  sentence ("1,200 units, Friday — சரியா?"). If the other person's next turn
  is a clear yes, the numbers count as confirmed (NUM-09).
- Only quantities, prices, percentages and dates are read back, not times of
  day or counts under 10 (NUM-10), unless "read back every number" is on (the
  PRD guardrail, NUM-11).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field

from mozhi.features.numbers import Value, significant

MAX_REPEATS = 2
ANSWER_WINDOW_S = 45.0  # a "yes" this soon after the question confirms it

PENDING, ASKED, CONFIRMED, NOT_CONFIRMED = "pending", "asked", "confirmed", "not_confirmed"

_YES = re.compile(
    r"^\W*(yes|yeah|yep|yup|ya|correct|right|ok|okay|sure|exactly|confirmed|haan|ha|"
    r"ஆமா|ஆமாம்|ஆம்|சரி|கரெக்ட்|ஓகே|हाँ|हां|हाँजी|जी|सही|ठीक|बिल्कुल|बिलकुल)(?![\w\u0B80-\u0BFF\u0900-\u097F])",
    re.IGNORECASE,
)


def is_yes(text: str) -> bool:
    return bool(_YES.match((text or "").strip()))


def readback_values(values: list[Value], every_number: bool = False) -> list[Value]:
    if every_number:
        return [v for v in values if v.kind != "number" or float(v.value) >= 1]
    return [v for v in values if v.kind != "time" and significant(v)]


@dataclass
class Card:
    id: str
    side: str  # "them": a card for the host; "you": a question spoken to them
    turn: int
    values: list[str]  # displays, in the host's language
    spoken: list[str] = field(default_factory=list)  # as written in the translation
    mismatch: list[dict] = field(default_factory=list)
    state: str = PENDING
    repeats: int = 0
    created: float = field(default_factory=time.time)

    def as_event(self) -> dict:
        d = asdict(self)
        d["can_repeat"] = self.repeats < MAX_REPEATS
        return d


class ReadbackTracker:
    def __init__(self, every_number: bool = False):
        self.every_number = every_number
        self.cards: dict[str, Card] = {}
        self._question: Card | None = None

    def for_outgoing(self, turn: int, numbers: dict) -> Card | None:
        """The host's numbers, as the other person will hear them."""
        values = readback_values(numbers.get("_target_values", []), self.every_number)
        if not values:
            return None
        card = Card(
            id=f"you-{turn}",
            side="you",
            turn=turn,
            values=[v.display for v in values],
            spoken=[v.text for v in values],
            mismatch=list(numbers.get("mismatch", [])),
            state=ASKED,
            created=time.time(),
        )
        self.cards[card.id] = card
        self._question = card
        return card

    def for_incoming(self, turn: int, numbers: dict) -> Card | None:
        """The other person's numbers, as the host heard them (a card to confirm)."""
        values = readback_values(numbers.get("_target_values", []), self.every_number)
        mismatch = list(numbers.get("mismatch", []))
        if not values and not mismatch:
            return None
        shown = [v.display for v in values]
        for m in mismatch:  # a number lost in translation: show what their words said
            if m.get("source") and m["source"] not in shown:
                shown.append(m["source"])
        card = Card(id=f"them-{turn}", side="them", turn=turn, values=shown, mismatch=mismatch)
        self.cards[card.id] = card
        return card

    def answer(self, *texts: str, now: float | None = None) -> Card | None:
        """The other person's reply to the host's question: a clear yes confirms it."""
        q = self._question
        if q is None or q.state != ASKED:
            return None
        now = now or time.time()
        self._question = None  # only their next turn counts as the answer
        if now - q.created > ANSWER_WINDOW_S:
            return None
        if any(is_yes(t) for t in texts if t):
            q.state = CONFIRMED
            return q
        return None

    def correct(self, card_id: str) -> Card | None:
        card = self.cards.get(card_id)
        if card is not None:
            card.state = CONFIRMED
        return card

    def repeat(self, card_id: str) -> Card | None:
        """Count a repeat request; None if the card is unknown or has used both."""
        card = self.cards.get(card_id)
        if card is None or card.repeats >= MAX_REPEATS:
            return None
        card.repeats += 1
        return card

    def finish(self) -> None:
        for card in self.cards.values():
            if card.state in (PENDING, ASKED):
                card.state = NOT_CONFIRMED

    def summary(self) -> dict:
        states = [c.state for c in self.cards.values()]
        return {
            "cards": len(states),
            "confirmed": states.count(CONFIRMED),
            "not_confirmed": states.count(NOT_CONFIRMED)
            + states.count(PENDING)
            + states.count(ASKED),
            "repeats": sum(c.repeats for c in self.cards.values()),
        }
