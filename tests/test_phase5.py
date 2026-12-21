"""Phase 5: numbers, glossary, read-back, summary, history, consent, flags, cost caps."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime

import pytest
from test_phase2 import FakeClient
from test_phase4 import StubPipeline, TapSink

from mozhi.engine.gating import EchoAwareGate, EchoGate, Envelope, OutgoingTap
from mozhi.engine.pipeline import PASSTHROUGH, PAUSED, TRANSLATING, Pipeline, Turn
from mozhi.engine.routing import plan
from mozhi.features import cues
from mozhi.features import numbers as nm
from mozhi.features import summary as sm
from mozhi.features.glossary import Glossary, Term, load_saved, save_saved
from mozhi.features.readback import (
    ASKED,
    CONFIRMED,
    MAX_REPEATS,
    NOT_CONFIRMED,
    ReadbackTracker,
    is_yes,
)
from mozhi.storage import calls as st

TODAY = date(2026, 12, 21)  # a Monday


def shows(text, lang="en"):
    return [v.display for v in nm.extract(text, lang, TODAY)]


# ---- numbers (F11, NUM-01..07) ----


def test_number_set_accuracy_is_at_least_95_percent():
    from number_accuracy import score

    result = score()
    assert result["sentences"] >= 100
    assert result["accuracy"] >= 0.95, result["failures"][:5]


@pytest.mark.parametrize(
    "text,lang,want",
    [
        ("Send 1,200 units by Friday", "en", ["1,200 units", "Fri, 25 Dec"]),
        ("the total is 5.82 lakh rupees", "en", ["₹5,82,000"]),
        ("twelve hundred boxes at 4 in the evening", "en", ["1,200 boxes", "4:00 PM"]),
        ("ஆயிரத்து இருநூறு பீஸ் நாளைக்கு", "ta", ["1,200 pieces", "Tue, 22 Dec"]),
        ("ढाई लाख रुपये परसों तक", "hi", ["₹2,50,000", "Wed, 23 Dec"]),
        ("code XQ2 is not a number", "en", []),
    ],
)
def test_extract_examples(text, lang, want):
    assert shows(text, lang) == want


def test_indian_and_international_grouping():
    assert nm.indian(582000) == "5,82,000" and nm.indian(12000000) == "1,20,00,000"
    assert nm.international(582000) == "582,000"


def test_cross_check_catches_a_changed_number():
    src = nm.extract("total 5,82,000 rupees", "en", TODAY)
    tgt = nm.extract("மொத்தம் 5,80,000 ரூபாய்", "ta", TODAY)
    mismatch = nm.cross_check(src, tgt)
    assert mismatch and mismatch[0]["source"] == "₹5,82,000"
    same = nm.extract("மொத்தம் 5,82,000 ரூபாய்", "ta", TODAY)
    assert nm.cross_check(src, same) == []


def test_cross_check_ignores_small_counts():
    src = nm.extract("two boxes", "en", TODAY)
    assert nm.cross_check(src, nm.extract("மூன்று பெட்டி", "ta", TODAY)) == []


def test_digits_for_translation_writes_big_number_words_as_digits():
    assert "1200" in nm.digits_for_translation("twelve hundred units", "en", TODAY).replace(",", "")
    out = nm.digits_for_translation("ஆயிரத்து இருநூறு பீஸுக்கு", "ta", TODAY)
    assert "1" in out and "க்கு" in out
    assert nm.digits_for_translation("two boxes", "en", TODAY) == "two boxes"  # small: left alone


def test_analyze_and_public():
    a = nm.analyze("send 1,200 units", "en", "1,200 யூனிட் அனுப்பு", "ta", TODAY)
    assert a["mismatch"] == [] and a["_target_values"]
    pub = nm.public(a)
    assert not any(k.startswith("_") for k in pub)
    json.dumps(pub)


# ---- glossary (F15, CON-09) ----


class Src:
    samplerate = 16000


def glossary():
    return Glossary.build(
        [{"term": "SKU", "say_as": "S K U"}, "Murugan Steels"],
        [{"term": "Coimbatore", "heard_as": ["கோயம்புத்தூர்", "कोयंबटूर"]}],
    )


def test_glossary_protect_restore_round_trip():
    g = glossary()
    sent, mapping = g.protect("Murugan Steels ships from Coimbatore, Coimbatore again")
    assert "Coimbatore" not in sent and "Murugan" not in sent
    assert len(mapping) == 2 and sent.count("XQ") == 3  # one token per term, reused
    back, missing = g.restore(sent.replace("ships from", "அனுப்புகிறது"), mapping)
    assert "Murugan Steels" in back and back.count("Coimbatore") == 2 and missing == []


def test_glossary_reports_a_lost_placeholder():
    g = glossary()
    sent, mapping = g.protect("Coimbatore and SKU")
    lost = sent.split()[0]
    _back, missing = g.restore(sent.replace(lost, "கோவை"), mapping)
    assert missing == [mapping[lost]]


def test_glossary_never_reuses_a_code_already_in_the_sentence():
    sent, mapping = glossary().protect("XQ1 to Coimbatore")
    assert "XQ1" not in mapping and sent.startswith("XQ1 to ")


def test_glossary_whole_words_only_and_suffixes_in_tamil():
    g = glossary()
    assert g.protect("SKUs and the SKU")[0] == "SKUs and the XQ1"
    assert g.canonical("கோயம்புத்தூருக்கு போ") == "Coimbatore-க்கு போ"
    assert g.canonical("கோயம்புத்தூர்லிருந்து") == "Coimbatore-லிருந்து"
    sent, mapping = g.protect("கோயம்புத்தூருக்கு 1200 பீஸ்")
    assert sent == "XQ1-க்கு 1200 பீஸ்" and mapping == {"XQ1": "Coimbatore"}
    assert g.canonical("कोयंबटूर से") == "Coimbatore से"


def test_glossary_say_as_only_for_the_voice():
    g = glossary()
    assert g.for_speech("check the SKU") == "check the S K U"
    assert g.canonical("check the sku") == "check the SKU"


def test_glossary_merges_saved_and_per_call():
    g = Glossary.build(["Tiruppur"], [{"term": "tiruppur", "say_as": "Thiruppur"}])
    assert len(g) == 1 and g.terms[0].say_as == "Thiruppur"
    assert Term.from_any("") is None and Term.from_any(
        {"term": " x ", "heard_as": "a, b"}
    ).heard_as == ["a", "b"]


def test_saved_glossary_file_round_trip():
    save_saved(["SKU", {"term": "MHE", "say_as": "M H E"}, "", 5])
    assert [t["term"] for t in load_saved()] == ["SKU", "MHE"]


@pytest.mark.parametrize(
    "src,tgt",
    [("en", "ta"), ("en", "hi"), ("ta", "en"), ("hi", "en"), ("ta", "hi"), ("hi", "ta")],
)
def test_glossary_survives_all_six_directions_in_the_pipeline(src, tgt):
    """Text translate keeps the placeholder; into English the spelling is made canonical."""
    g = glossary()
    d = next(x for x in plan(src, tgt) if x.source == src and x.target == tgt)
    word = {"en": "Coimbatore", "ta": "கோயம்புத்தூர்", "hi": "कोयंबटूर"}[src]

    class Client(FakeClient):
        async def translate(self, text, source, target, mode=None):
            # a translator that keeps codes but would mangle the name itself
            return text.replace("Coimbatore", "Kovai").replace("கோயம்புத்தூர்", "Kovai")

    p = Pipeline(d, Client([]), Src(), [], glossary=g)
    turn = Turn(index=1, direction=p.label, wall_start=0.0)
    if d.stt_mode == "translate":  # into English: STT translates; Mozhi fixes the spelling
        out = g.canonical(f"ship it from {word}")
    else:
        out = asyncio.run(p._translate(turn, f"{word} 1200"))
    assert "Coimbatore" in out and "Kovai" not in out and turn.glossary_note == ""


def test_pipeline_translates_again_when_a_placeholder_is_lost():
    d = next(x for x in plan("en", "ta") if x.source == "en")
    calls = []

    class Client(FakeClient):
        async def translate(self, text, source, target, mode=None):
            calls.append(text)
            return "கோவை" if "XQ" in text else "கோவை shipment"

    p = Pipeline(d, Client([]), Src(), [], glossary=glossary())
    turn = Turn(index=1, direction=p.label, wall_start=0.0)
    asyncio.run(p._translate(turn, "Coimbatore shipment"))
    assert len(calls) == 2 and "XQ" not in calls[1]
    assert "Coimbatore" in turn.glossary_note


def test_speech_text_applies_hook_and_say_as_but_not_to_announcements():
    d = next(x for x in plan("en", "ta") if x.source == "en")
    p = Pipeline(d, FakeClient([]), Src(), [], glossary=glossary(),
                 speak_hook=lambda turn, text: text + " சரியா?")  # fmt: skip
    t = Turn(index=1, direction=p.label, wall_start=0.0)
    assert p._speech_text(t, "SKU 1,200") == "S K U 1,200 சரியா?"
    a = Turn(index=2, direction=p.label, wall_start=0.0, announcement="consent")
    assert p._speech_text(a, "வணக்கம்") == "வணக்கம்"


def test_announce_only_while_translating():
    async def go():
        d = next(x for x in plan("en", "ta") if x.source == "en")
        events = []
        p = Pipeline(d, FakeClient([]), Src(), [], on_event=lambda k, x: events.append(k))
        t = p.announce("வணக்கம்", "consent")
        assert t is not None and t.announcement == "consent" and "announce" in events
        p.set_mode(PAUSED)
        assert p.announce("வணக்கம்", "consent") is None
        assert "announcement" in t.metrics()

    asyncio.run(go())


# ---- read-back (F11) ----


def nums(text, lang, translated, tlang):
    return nm.analyze(text, lang, translated, tlang, TODAY)


def test_is_yes_in_three_languages():
    assert all(is_yes(x) for x in ("Yes, correct", "ஆமா சரி", "हाँ जी", "correct"))
    assert not any(is_yes(x) for x in ("no", "இல்லை", "नहीं", "yesterday"))


def test_outgoing_card_asks_and_their_yes_confirms():
    rb = ReadbackTracker()
    card = rb.for_outgoing(1, nums("1,200 units", "en", "1,200 யூனிட்", "ta"))
    assert card.state == ASKED and card.values == ["1,200 units"]
    assert rb.answer("ஆமா", "Yes", now=card.created + 5) is card and card.state == CONFIRMED


def test_their_answer_only_counts_once_and_in_time():
    rb = ReadbackTracker()
    card = rb.for_outgoing(1, nums("1,200 units", "en", "1,200 யூனிட்", "ta"))
    assert rb.answer("something else", now=card.created + 1) is None
    assert rb.answer("yes", now=card.created + 2) is None  # only the next turn answers
    card2 = rb.for_outgoing(2, nums("500 units", "en", "500 யூனிட்", "ta"))
    assert rb.answer("yes", now=card2.created + 60) is None  # too late
    rb.finish()
    assert card.state == NOT_CONFIRMED and rb.summary()["not_confirmed"] == 2


def test_incoming_card_shows_numbers_lost_in_translation():
    rb = ReadbackTracker()
    n = nums("மொத்தம் 5,82,000 ரூபாய்", "ta", "total 5,80,000 rupees", "en")
    card = rb.for_incoming(3, n)
    assert "₹5,82,000" in card.values and card.mismatch
    assert rb.for_incoming(4, nums("two boxes", "en", "இரண்டு பெட்டி", "ta")) is None


def test_repeat_is_capped_and_correct_confirms():
    rb = ReadbackTracker()
    card = rb.for_incoming(1, nums("1,200 units", "en", "1,200 யூனிட்", "ta"))
    for _ in range(MAX_REPEATS):
        assert rb.repeat(card.id) is card
    assert rb.repeat(card.id) is None and card.as_event()["can_repeat"] is False
    assert rb.correct(card.id).state == CONFIRMED and rb.repeat("nope") is None


def test_every_number_setting_includes_small_counts():
    n = nums("two boxes", "en", "இரண்டு பெட்டி", "ta")
    assert ReadbackTracker().for_outgoing(1, n) is None
    assert ReadbackTracker(every_number=True).for_outgoing(1, n) is not None


def test_confirmation_question_is_in_their_language():
    assert cues.confirmation_question(["1,200 units"], "ta").endswith("சரியா?")
    assert cues.confirmation_question(["1,200 units"], "hi").endswith("सही है?")
    assert set(cues.CONSENT_LINE) == {"en", "ta", "hi"}


# ---- session: read-back, consent line, flags, cost caps ----


class AnnouncingStub(StubPipeline):
    def __init__(self, label):
        super().__init__(label)
        self.announced = []

    def announce(self, text, kind):
        if self.mode != TRANSLATING:
            return None
        self.announced.append((kind, text))
        return Turn(index=99, direction=self.label, wall_start=0.0, announcement=kind)


def session(tmp_path=None, **cfg):
    from mozhi.engine.session import CallConfig, CallSession

    events = []
    s = CallSession(CallConfig(**cfg), FakeClient([]))
    s._on_event = lambda side, kind, data: events.append((kind, data))
    s.outgoing, s.incoming = AnnouncingStub("en->ta"), AnnouncingStub("ta->en")
    s.gate = EchoAwareGate(EchoGate(TapSink()), OutgoingTap(TapSink()), Envelope())
    if tmp_path is not None:
        s.record = st.CallRecord("en", "ta", datetime(2026, 12, 21, 14, 5), tmp_path)
    return s, events


def test_outgoing_numbers_add_the_question_and_their_yes_confirms(tmp_path):
    s, events = session(tmp_path)
    t = Turn(index=1, direction="en->ta", wall_start=0.0, source_text="Send 1,200 units")
    spoken = s._outgoing_speech(t, "1,200 யூனிட் அனுப்புங்க")
    assert spoken.endswith("சரியா?") and t.numbers["_target_values"]
    s._turn_done(
        "you", s.outgoing_dir, {"turn": 1, "source_text": t.source_text, "target_text": "x"}
    )
    reply = Turn(
        index=1, direction="ta->en", wall_start=0.0, source_text="ஆமா சரி", target_text="Yes, right"
    )
    s.incoming.turns.append(reply)
    s._turn_done(
        "them", s.incoming_dir, {"turn": 1, "source_text": "ஆமா சரி", "target_text": "Yes, right"}
    )
    assert s.record.find("you-1")["readback"]["state"] == CONFIRMED
    assert [d["state"] for k, d in events if k == "readback"] == [ASKED, CONFIRMED]


def test_readback_off_adds_nothing():
    s, _ = session(readback=False)
    t = Turn(index=1, direction="en->ta", wall_start=0.0, source_text="Send 1,200 units")
    assert s._outgoing_speech(t, "1,200 யூனிட்") == "1,200 யூனிட்"


def test_incoming_card_and_repeat_request(tmp_path):
    s, events = session(tmp_path)
    t = Turn(
        index=2,
        direction="ta->en",
        wall_start=0.0,
        source_text="1,200 பீஸ்",
        target_text="1,200 pieces",
    )
    s.incoming.turns.append(t)
    data = {"turn": 2, "source_text": t.source_text, "target_text": t.target_text}
    s._turn_done("them", s.incoming_dir, data)
    assert data["numbers"]["target"] and s.readbacks.cards["them-2"]
    s._readback_action("them-2", "repeat")
    assert s.outgoing.announced == [("repeat", cues.REPEAT_REQUEST["ta"])]
    s.outgoing.set_mode(PAUSED)
    s._readback_action("them-2", "repeat")  # can't be said while paused: not counted
    assert s.readbacks.cards["them-2"].repeats == 1
    s._readback_action("them-2", "correct")
    assert s.record.find("them-2")["readback"]["state"] == CONFIRMED


def test_intro_plays_once_on_their_first_words():
    s, events = session(they_speak="ta")
    handle = s._side_handler("them")
    handle("speech_end", {"turn": 1})
    handle("speech_end", {"turn": 2})
    assert s.outgoing.announced == [("consent", cues.CONSENT_LINE["ta"])] and s.intro_played
    assert ("intro", {"played": True, "auto": True}) in events


def test_intro_waits_when_paused_and_not_when_host_says_it():
    s, _ = session()
    s.outgoing.set_mode(PAUSED)
    s._play_intro()
    assert not s.intro_played
    s2, _ = session(consent="self")
    s2._side_handler("them")("speech_end", {"turn": 1})
    assert not s2.intro_played and s2.outgoing.announced == []


def test_flag_turn_updates_the_record(tmp_path):
    s, events = session(tmp_path)
    s.record.add_turn("Them", "ta", "en", 0.0, "a", "b", key="them-1")
    s._flag_turn("them", 1, True)
    assert s.record.find("them-1")["flagged"] is True
    assert ("flagged", {"side": "them", "turn": 1, "flagged": True}) in events


def test_cost_warns_then_caps_into_passthrough_then_lifts():
    s, events = session(cost_cap_call=10.0)
    s.client.usage.translate_chars = 4100  # ₹8.2
    s._check_cost()
    assert "cost_near" in s.active_warnings and not s.capped
    s.client.usage.translate_chars = 5100  # ₹10.2
    s._check_cost()
    assert s.capped and s.active_warnings["cost_cap"]["action"] == "lift_cap"
    assert (s.outgoing.mode, s.incoming.mode) == (PASSTHROUGH, PASSTHROUGH)
    assert "cost_near" not in s.active_warnings
    s._lift_cap()
    assert not s.capped and s.outgoing.mode == TRANSLATING and "cost_cap" not in s.active_warnings
    s.client.usage.translate_chars = 9000
    s._check_cost()
    assert not s.capped  # lifted for the rest of this call


def test_monthly_cap_counts_earlier_calls():
    s, _ = session(cost_cap_month=100.0, month_spent=99.5)
    s.client.usage.translate_chars = 500  # ₹1
    s._check_cost()
    assert s.capped and "monthly" in s.active_warnings["cost_cap"]["text"]


# ---- storage and history ----


def make_call(root, minute=5, turns=True):
    rec = st.CallRecord("en", "ta", datetime(2026, 12, 21, 14, minute), root, glossary=["SKU"])
    if turns:
        rec.add_turn("Mozhi", "en", "ta", 1.0, "", "வணக்கம்", key="mozhi-9", announcement="consent")
        rec.add_turn("You", "en", "ta", 2.0, "Send 1,200 units", "1,200 யூனிட்", key="you-1",
                     readback={"values": ["1,200 units"], "state": "confirmed"})  # fmt: skip
        rec.add_turn("Them", "ta", "en", 3.0, "சரி", "OK", key="them-1")
    rec.update_turn("them-1", flagged=True)
    rec.end(datetime(2026, 12, 21, 14, minute + 3), cost_inr=12.345)
    return rec


def test_call_json_and_transcript(tmp_path):
    rec = make_call(tmp_path)
    data = json.loads(rec.call_path.read_text(encoding="utf-8"))
    assert data["id"] == "2026-12-21_1405" and data["cost_inr"] == 12.35 and data["minutes"] == 3.0
    assert len(data["turns"]) == 3 and data["turns"][2]["flagged"]
    md = rec.transcript_path.read_text(encoding="utf-8")
    assert (
        "Mozhi" in md
        and "numbers read back (1,200 units): ✓ confirmed" in md
        and "flagged" in md.lower()
    )


def test_history_list_load_delete_and_month_cost(tmp_path):
    make_call(tmp_path, 5)
    make_call(tmp_path, 30)
    calls = st.list_calls(tmp_path)
    assert [c["id"] for c in calls] == ["2026-12-21_1430", "2026-12-21_1405"]
    assert calls[0]["turns"] == 2 and calls[0]["flagged"] == 1 and not calls[0]["has_summary"]
    assert st.month_cost(2026, 12, tmp_path) == 24.7 and st.month_cost(2026, 11, tmp_path) == 0
    assert st.save_summary("2026-12-21_1405", {"decisions": []}, tmp_path)
    assert st.load_call("2026-12-21_1405", tmp_path)["summary"] == {"decisions": []}
    assert st.update_call("2026-12-21_1405", tmp_path, copied=1)["copied"] == 1
    assert st.delete_call("2026-12-21_1430", tmp_path) and len(st.list_calls(tmp_path)) == 1


@pytest.mark.parametrize(
    "bad", ["..", "../x", "2026-12-21_1405/../../x", "C:\\Windows", "", None, 5]
)
def test_call_dir_rejects_paths_outside_the_calls_folder(tmp_path, bad):
    assert st.call_dir(bad, tmp_path) is None
    assert st.delete_call(bad, tmp_path) is False


def test_calls_before_phase5_load_from_metrics(tmp_path):
    d = tmp_path / "2026-12-20_2154"
    d.mkdir()
    (d / "metrics.json").write_text(json.dumps({
        "languages": {"you_speak": "en", "they_speak": "ta"},
        "outgoing": {"turns": [{"turn": 1, "wall_start": 10.0, "source_text": "hi", "target_text": "வணக்கம்"}]},
        "incoming": {"turns": [{"turn": 1, "wall_start": 70.0, "source_text": "சரி", "target_text": "ok"},
                               {"turn": 2, "wall_start": 80.0, "source_text": "", "target_text": ""}]},
        "usage": {"cost_inr": 3.8},
    }), encoding="utf-8")  # fmt: skip
    call = st.load_call("2026-12-20_2154", tmp_path)
    assert [t["key"] for t in call["turns"]] == ["you-1", "them-1"]
    assert call["minutes"] == 1.0 and call["cost_inr"] == 3.8 and call["summary"] is None
    assert call["started"].startswith("2026-12-20T21:54")


# ---- after-call summary (F12) ----


def sample_call():
    return {
        "id": "2026-12-21_1405",
        "started": "2026-12-21T14:05:00",
        "you_speak": "en",
        "they_speak": "ta",
        "turns": [
            {"speaker": "mozhi", "announcement": "consent", "source": "", "target": "வணக்கம்", "source_lang": "en", "target_lang": "ta"},
            {"speaker": "you", "time": "14:05:20", "source": "Can we confirm 1,200 units for Friday?", "target": "Friday-க்கு 1,200 units confirm பண்ணலாமா?", "source_lang": "en", "target_lang": "ta",
             "readback": {"values": ["1,200 units", "Fri, 25 Dec"], "state": "confirmed"}},
            {"speaker": "them", "time": "14:05:31", "source": "ஒரு பீஸ் 485 ரூபாய், மொத்தம் 5,82,000", "target": "₹485 per piece, total 5,80,000", "source_lang": "ta", "target_lang": "en",
             "readback": {"values": ["₹485", "5,80,000"], "state": "not_confirmed"}},
        ],
    }  # fmt: skip


REPLY = """```json
{"decisions": [{"text": "Dispatch 1,200 units on Friday.", "text_other": "வெள்ளிக்கிழமை 1,200 யூனிட் அனுப்புவது."}],
 "numbers": [{"label": "Units", "label_other": "யூனிட்கள்", "value": "1,200 units", "confirmed": false},
             {"label": "Total", "label_other": "மொத்தம்", "value": "₹5,82,000", "confirmed": true},
             {"label": "Discount", "label_other": "தள்ளுபடி", "value": "7%"}],
 "action_items": [{"text": "Send the invoice", "text_other": "இன்வாய்ஸ் அனுப்பு", "owner": "host", "due": "2026-12-24"},
                  {"text": "Pay", "text_other": "", "owner": "other", "due": "next week"}, {"text": ""}]}
```"""


def test_transcript_lines_skip_announcements_and_note_readbacks():
    lines = sm.transcript_lines(sample_call())
    assert len(lines) == 2 and lines[0].startswith("[14:05:20] HOST (English)")
    assert "numbers confirmed on the call: 1,200 units" in lines[0]
    assert "Monday, 21 December 2026" in sm.build_prompt(sample_call(), lines)


def test_parse_summary_cleans_the_reply():
    s = sm.parse_summary(REPLY)
    assert len(s["decisions"]) == 1 and len(s["numbers"]) == 3 and len(s["action_items"]) == 2
    assert s["action_items"][1]["due"] == ""  # not a date
    assert all(n["confirmed"] is False for n in s["numbers"])  # never taken from the LLM
    for bad in ("", "no json here", '{"foo": 1}', "{bad json}"):
        with pytest.raises(sm.SummaryError):
            sm.parse_summary(bad)


def test_check_numbers_uses_the_call_not_the_llm():
    s = sm.check_numbers(sm.parse_summary(REPLY), sample_call())
    by = {n["value"]: n for n in s["numbers"]}
    assert by["1,200 units"]["confirmed"] and not by["1,200 units"]["check"]
    assert not by["₹5,82,000"]["confirmed"] and not by["₹5,82,000"]["check"]  # said, not confirmed
    assert by["7%"]["check"] and "Not heard" in by["7%"]["note"]  # nobody said it
    extra = [n for n in s["numbers"] if n.get("from_readback")]
    assert [(n["value"], n["confirmed"]) for n in extra] == [
        ("Fri, 25 Dec", True),  # confirmed on the call, left out by the LLM
        ("₹485", False),
        ("5,80,000", False),
    ]
    assert extra[0]["label"] == "Confirmed on the call"
    assert extra[1]["label_other"] == "அழைப்பில் சொன்னது, உறுதி செய்யப்படவில்லை"


def test_due_dates_come_from_the_words_said():
    s = {"action_items": [
        {"text": "Send the invoice", "due": "", "when_said": "tomorrow"},
        {"text": "Pay", "due": "2025-12-22", "when_said": "this evening"},  # wrong year
        {"text": "Load", "due": "2026-12-24", "when_said": ""},
        {"text": "Call back", "due": "", "when_said": "after the delivery"},
    ]}  # fmt: skip
    sm.resolve_dues(s, TODAY)
    assert [a["due"] for a in s["action_items"]] == ["2026-12-22", "2026-12-21", "2026-12-24", ""]


def test_summarize_retries_once_then_fails():
    class Provider:
        name = "fake"

        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = 0

        async def complete(self, system, user):
            self.calls += 1
            return self.replies.pop(0)

    p = Provider(["not json", REPLY])
    out = asyncio.run(sm.summarize_call(p, sample_call()))
    assert p.calls == 2 and out["provider"] == "fake" and out["decisions"]
    with pytest.raises(sm.SummaryError):
        asyncio.run(sm.summarize_call(Provider(["x", "y"]), sample_call()))
    empty = asyncio.run(sm.summarize_call(Provider([]), {"turns": []}))
    assert sm.is_empty(empty)


def test_long_calls_are_split_and_merged():
    lines = ["x" * 100] * 50
    chunks = sm._chunks(lines, limit=1000)
    assert len(chunks) > 1 and sum(len(c) for c in chunks) == 50
    a = {
        "decisions": [{"text": "Ship Friday"}],
        "numbers": [{"value": "1,200 units"}],
        "action_items": [],
    }
    b = {
        "decisions": [{"text": "ship friday"}, {"text": "Pay later"}],
        "numbers": [],
        "action_items": [],
    }
    merged = sm._merge([a, b])
    assert [d["text"] for d in merged["decisions"]] == ["Ship Friday", "Pay later"]


def test_whatsapp_text_has_both_languages_with_bold_headings():
    s = sm.check_numbers(sm.parse_summary(REPLY), sample_call())
    text = sm.whatsapp_text(s, sample_call())
    en, ta = text.split("\n\n")
    assert en.startswith("*Call summary* · 21 Dec 2026\n*Decisions*\n• Dispatch 1,200 units")
    assert "• Units: 1,200 units ✓ confirmed" in en and "⚠ check" in en
    assert "(Owner: Me, Due: Thu, 24 Dec)" in en
    assert ta.startswith("*அழைப்பின் சுருக்கம்* · 21 Dec 2026")
    assert "• யூனிட்கள்: 1,200 units ✓ உறுதி செய்யப்பட்டது" in ta
    assert "இன்வாய்ஸ் அனுப்பு" in ta and "• Pay" in ta  # falls back when there's no translation
    assert "**" not in text and "#" not in text  # WhatsApp bold is a single *


def test_whatsapp_text_for_an_empty_summary():
    text = sm.whatsapp_text({"decisions": [], "numbers": [], "action_items": []}, sample_call())
    assert "No decisions or action items" in text and "எதுவும் பதிவாகவில்லை" in text


def test_summary_markdown_heading_levels():
    md = sm.summary_markdown(sm.parse_summary(REPLY), sample_call())
    assert "## Call summary · 21 Dec 2026" in md and "### Decisions" in md
    assert "## அழைப்பின் சுருக்கம்" in md and "*" not in md.replace("**", "")


def test_rendered_transcript_includes_the_summary(tmp_path):
    rec = make_call(tmp_path)
    md = st.render_transcript(rec.data, "## Call summary\n")
    assert "## Call summary" in md and "Send 1,200 units" in md


# ---- UI bridge ----


def test_caption_mapper_turns_announcements_into_mozhi_captions():
    from mozhi.ui.bridge import CaptionMapper

    out = []
    m = CaptionMapper("en", "ta", out.append)
    m.handle("you", "announce", {"turn": 7, "text": "வணக்கம்", "kind": "consent"})
    m.handle(
        "you",
        "turn_done",
        {"turn": 7, "source_text": "", "target_text": "வணக்கம்", "announcement": "consent"},
    )
    assert out[-1]["side"] == "mozhi" and out[-1]["state"] == "done"
    m.handle("them", "turn_done", {"turn": 1, "source_text": "a", "target_text": "b",
                                   "numbers": {"target": [{"display": "₹485"}], "mismatch": [{"source": "x"}]}})  # fmt: skip
    assert out[-1]["mismatch"] == [{"source": "x"}]


def test_api_readback_and_flag_validate_their_input():
    from mozhi.ui.bridge import Api

    class Pump:
        def push(self, event, to=("main", "live")):
            pass

    api = Api(pump=Pump())
    assert api.readback("you-1", "delete") is False
    assert api.flag_turn("other", 1) is False and api.flag_turn("you", "1") is False
    assert api.readback("you-1", "correct") is False  # no call running


def test_voice_list_covers_each_language_and_both_genders():
    from mozhi.ui.bridge import VOICES

    assert {v["gender"] for v in VOICES} == {"male", "female"}
    assert all({"id", "label", "gender", "made_for"} <= set(v) for v in VOICES)
    assert len({v["id"] for v in VOICES}) == len(VOICES)


def test_clipboard_round_trip():
    from mozhi.ui import clipboard

    text = "*Call summary*\n• 1,200 units ✓ உறுதி"
    if not clipboard.set_text(text):
        pytest.skip("clipboard busy")
    assert clipboard.get_text() == text


def test_tamil_source_translates_plainly_first_and_keeps_the_term():
    d = next(x for x in plan("ta", "hi") if x.source == "ta")
    calls = []

    class Client(FakeClient):
        async def translate(self, text, source, target, mode=None):
            calls.append(text)
            return "कोयंबटूर भेज दीजिए"  # Sarvam kept the name (in Hindi script)

    p = Pipeline(d, Client([]), Src(), [], glossary=glossary())
    turn = Turn(index=1, direction=p.label, wall_start=0.0)
    out = asyncio.run(p._translate(turn, "கோயம்புத்தூருக்கு அனுப்புங்க"))
    assert out == "Coimbatore भेज दीजिए" and len(calls) == 1 and "XQ" not in calls[0]


def test_sentences_without_terms_skip_the_glossary():
    d = next(x for x in plan("en", "ta") if x.source == "en")
    calls = []

    class Client(FakeClient):
        async def translate(self, text, source, target, mode=None):
            calls.append(text)
            return "சரி"

    p = Pipeline(d, Client([]), Src(), [], glossary=glossary())
    asyncio.run(p._translate(Turn(index=1, direction=p.label, wall_start=0.0), "okay fine"))
    assert calls == ["okay fine"]
    assert glossary().terms_in("SKU at Coimbatore, coimbatore") == ["SKU", "Coimbatore"]


def test_summary_fields_in_the_wrong_language_are_swapped_or_asked_again():
    s = {"decisions": [{"text": "200 किलो हल्दी", "text_other": "200 கிலோ மஞ்சள்"}],
         "numbers": [{"label": "Price per kg", "label_other": "प्रति किलो"}], "action_items": []}  # fmt: skip
    assert sm.fix_languages(s, "ta", "hi") == 1  # the English label can't be fixed by a swap
    assert s["decisions"][0]["text"] == "200 கிலோ மஞ்சள்"

    good = sm.parse_summary(REPLY)
    bad = json.loads(json.dumps(good))
    bad["decisions"][0]["text_other"] = "Dispatch on Friday"

    class Provider:
        name = "fake"

        def __init__(self):
            self.asks = []

        async def complete(self, system, user):
            self.asks.append(user)
            return json.dumps(bad if len(self.asks) == 1 else good, ensure_ascii=False)

    p = Provider()
    out = asyncio.run(sm.summarize_call(p, sample_call()))
    assert len(p.asks) == 2 and "Check the languages" in p.asks[1]
    assert out["decisions"][0]["text_other"].startswith("வெள்ளி")


def test_wrong_language_fields_are_translated_unless_a_number_changes():
    class Provider:
        async def translate(self, text, source, target):
            return {"Send the invoice": "இன்வாய்ஸ் அனுப்புங்க", "Pay 1,200": "1,000 கொடுங்க"}[text]

    s = {"decisions": [], "numbers": [],
         "action_items": [{"text": "Send the invoice", "text_other": "Send the invoice"},
                          {"text": "Pay 1,200", "text_other": "Pay 1,200"}]}  # fmt: skip
    fixed = asyncio.run(sm.repair_languages(Provider(), s, "en", "ta", TODAY))
    assert fixed == 1 and s["action_items"][0]["text_other"] == "இன்வாய்ஸ் அனுப்புங்க"
    assert s["action_items"][1]["text_other"] == "Pay 1,200"  # 1,200 became 1,000: kept as is


def test_summary_test_transcripts_are_well_formed():
    from summary_accuracy import DATA, score

    calls = json.loads(DATA.read_text(encoding="utf-8"))["calls"]
    assert len(calls) == 3 and {(c["you_speak"], c["they_speak"]) for c in calls} == {
        ("en", "ta"), ("en", "hi"), ("ta", "hi")}  # fmt: skip
    for call in calls:
        assert sm.transcript_lines(call)
        empty = {"decisions": [], "numbers": [], "action_items": []}
        assert score(call, empty)["ok"] is False  # the scorer can fail
