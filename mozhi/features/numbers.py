"""Numbers, units, prices, dates and times in English, Tamil and Hindi (F11).

Architecture.md §6.2. `extract(text, lang)` finds the values in one sentence and
normalises them:

    "1,200 units"            -> quantity 1200 units
    "ஆயிரத்து இருநூறு பெட்டி"  -> quantity 1200 boxes
    "डेढ़ लाख रुपये"            -> money 150000
    "₹485", "5 lakh"         -> money 485, number 500000
    "Friday", "நாளைக்கு", "15 जनवरी" -> date (resolved against the call's date)
    "10 AM", "பத்து மணிக்கு", "दस बजे"   -> time 10:00

`cross_check(source_values, target_values)` compares what was said with what
the translation says, so a changed or dropped number is flagged (NUM-03).

Words for numbers under 10 ("one", "ஒரு", "एक") are left out unless they carry
a unit, a price, a date or a time: they are mostly articles ("one more thing").
The cross-check also ignores bare numbers under 10, which translations often
turn from digits into words and back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

# ---- value ----


@dataclass(frozen=True)
class Value:
    kind: str  # number | quantity | money | percent | date | time
    value: float | str  # a number; "YYYY-MM-DD" for dates; "HH:MM" for times
    unit: str = ""  # canonical unit for quantities (units, boxes, kg, ...)
    text: str = ""  # the words as written in the sentence
    start: int = 0
    end: int = 0
    alts: tuple[str, ...] = ()  # other dates it may mean (Hindi कल: tomorrow or yesterday)
    ampm: str = ""  # "am" / "pm" for times, when said
    words: bool = field(default=False, compare=False)  # written as words, not digits
    nstart: int = field(default=0, compare=False)  # where the number itself is (no unit)
    nend: int = field(default=0, compare=False)

    @property
    def numeric(self) -> bool:
        return self.kind in ("number", "quantity", "money", "percent")

    @property
    def display(self) -> str:
        if self.kind == "money":
            return f"₹{indian(self.value)}"
        if self.kind == "percent":
            return f"{indian(self.value)}%"
        if self.kind == "quantity":
            unit = self.unit
            if float(self.value) == 1 and unit.endswith("s") and unit not in ("pieces",):
                unit = unit[:-1].removesuffix("e") if unit == "boxes" else unit[:-1]
            elif float(self.value) == 1 and unit == "pieces":
                unit = "piece"
            return f"{indian(self.value)} {unit}"
        if self.kind == "number":
            return indian(self.value)
        if self.kind == "date":
            return _date_display(str(self.value))
        if self.kind == "time":
            return _time_display(str(self.value), self.ampm)
        return str(self.value)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "value": self.value,
            "unit": self.unit,
            "text": self.text,
            "display": self.display,
        }


def indian(value) -> str:
    """1200 -> "1,200"; 120000 -> "1,20,000" (Indian grouping, NUM-02)."""
    v = float(value)
    whole = int(abs(v))
    frac = abs(v) - whole
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    if frac > 1e-9:
        s += f"{frac:.2f}".lstrip("0").rstrip("0").rstrip(".")
    return ("-" if v < 0 else "") + s


def international(value) -> str:
    v = float(value)
    return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}".rstrip("0").rstrip(".")


# ---- word tables ----

_EN_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9,
}  # fmt: skip
_EN_TEENS = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip
_EN_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_MULT = {
    "thousand": 1e3, "k": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
    "dozen": 12, "dozens": 12, "million": 1e6, "crore": 1e7, "crores": 1e7, "billion": 1e9,
    "हज़ार": 1e3, "हजार": 1e3, "लाख": 1e5, "करोड़": 1e7, "करोड": 1e7,
}  # fmt: skip
_ORDINAL_SUFFIX = {"st", "nd", "rd", "th"}

_HI_NUMBERS = (
    "शून्य एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह "
    "उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस "
    "तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस "
    "चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन "
    "छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ "
    "उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी "
    "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे "
    "बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()
_HI_EXTRA = {"छः": 6, "छे": 6, "छ": 6, "पाँच": 5, "उन्नीस": 19, "सत्रा": 17, "पन्द्रह": 15}
_HI_FIXED = {"डेढ़": 1.5, "डेढ": 1.5, "ढाई": 2.5, "आधा": 0.5}
_HI_MOD = {"साढ़े": 0.5, "साढे": 0.5, "सवा": 0.25, "पौने": -0.25}

# Tamil number words and their joining (sandhi) forms. Each is (value, kind).
_TA_FORMS: dict[str, tuple[float, str]] = {}


def _ta(value: float, kind: str, *forms: str) -> None:
    for f in forms:
        _TA_FORMS[f] = (value, kind)


_ta(1, "u", "ஒன்று", "ஒண்ணு", "ஒன்னு", "ஒன்ற", "ஒரு", "ஓர்")
_ta(2, "u", "இரண்டு", "ரெண்டு", "இரண்ட", "ரெண்ட")
_ta(3, "u", "மூன்று", "மூணு", "மூன்ற", "மூண")
_ta(4, "u", "நான்கு", "நாலு", "நான்க", "நால")
_ta(5, "u", "ஐந்து", "அஞ்சு", "ஐந்த", "அஞ்ச")
_ta(6, "u", "ஆறு", "ஆற")
_ta(7, "u", "ஏழு", "ஏழ")
_ta(8, "u", "எட்டு", "எட்ட")
_ta(9, "u", "ஒன்பது", "ஒம்பது", "ஒன்பத", "ஒம்பத")
_ta(10, "teen", "பத்து", "பத்த")
_ta(11, "teen", "பதினொன்று", "பதினொண்ணு", "பதினொன்னு")
_ta(12, "teen", "பன்னிரண்டு", "பன்னெண்டு", "பன்னிரெண்டு")
_ta(13, "teen", "பதிமூன்று", "பதிமூணு")
_ta(14, "teen", "பதினான்கு", "பதினாலு")
_ta(15, "teen", "பதினைந்து", "பதினஞ்சு")
_ta(16, "teen", "பதினாறு")
_ta(17, "teen", "பதினேழு")
_ta(18, "teen", "பதினெட்டு")
_ta(19, "teen", "பத்தொன்பது", "பத்தொம்பது")
_ta(20, "t", "இருபது", "இருபத்து", "இருபத்தி", "இருவது", "இருபத்")
_ta(30, "t", "முப்பது", "முப்பத்து", "முப்பத்தி", "முப்பத்")
_ta(40, "t", "நாற்பது", "நாற்பத்து", "நாப்பது", "நாப்பத்தி", "நாற்பத்தி")
_ta(50, "t", "ஐம்பது", "ஐம்பத்து", "அம்பது", "அம்பத்தி", "ஐம்பத்தி")
_ta(60, "t", "அறுபது", "அறுபத்து", "அறுவது", "அறுபத்தி")
_ta(70, "t", "எழுபது", "எழுபத்து", "எழுவது", "எழுபத்தி")
_ta(80, "t", "எண்பது", "எண்பத்து", "எம்பது", "எண்பத்தி")
_ta(90, "t", "தொண்ணூறு", "தொண்ணூற்று", "தொண்ணூத்தி")
_ta(100, "h", "நூறு", "நூற்று", "நூத்தி", "நூத்து")
_ta(200, "h", "இருநூறு", "இருநூற்று", "இருநூத்தி", "எறநூறு", "எறநூத்தி", "எறநூத்து")
_ta(300, "h", "முந்நூறு", "முன்னூறு", "முந்நூற்று", "முன்னூத்தி", "முன்னூற்று")
_ta(400, "h", "நானூறு", "நானூற்று", "நானூத்தி")
_ta(500, "h", "ஐநூறு", "ஐந்நூறு", "ஐநூற்று", "ஐநூத்தி", "அஞ்சுநூறு")
_ta(600, "h", "அறுநூறு", "அறுநூற்று", "அறுநூத்தி")
_ta(700, "h", "எழுநூறு", "எழுநூற்று", "எழுநூத்தி")
_ta(800, "h", "எண்ணூறு", "எண்ணூற்று", "எண்ணூத்தி")
_ta(900, "h", "தொள்ளாயிரம்", "தொள்ளாயிரத்து", "தொள்ளாயிரத்தி")
_ta(1e3, "m", "ஆயிரம்", "ஆயிரத்து", "ஆயிரத்தி", "ாயிரம்", "ாயிரத்து", "ாயிரத்தி")
_ta(1e5, "m", "லட்சம்", "லட்சத்து", "இலட்சம்", "லட்சத்தி", "லட்ச", "லச்சம்")
_ta(1e7, "m", "கோடி", "கோடியே")
_ta(0.5, "half", "அரை")
for _v, _forms in {
    1.5: ("ஒன்றரை", "ஒண்ணரை"),
    2.5: ("இரண்டரை", "ரெண்டரை"),
    3.5: ("மூன்றரை", "மூணரை"),
    4.5: ("நாலரை", "நான்கரை"),
    5.5: ("ஐந்தரை", "அஞ்சரை"),
    6.5: ("ஆறரை",),
    7.5: ("ஏழரை",),
    8.5: ("எட்டரை",),
    9.5: ("ஒன்பதரை", "ஒம்பதரை"),
    10.5: ("பத்தரை",),
    11.5: ("பதினொன்றரை",),
    12.5: ("பன்னிரண்டரை", "பன்னெண்டரை"),
}.items():
    _ta(_v, "fx", *_forms)
# Joined (sandhi) forms: இருபத்து + அஞ்சு -> இருபத்தஞ்சு, நூற்று + அம்பது -> நூற்றம்பது.
# A tens/hundreds stem ending in த் or ற் is followed by the next number with its first
# vowel written as a vowel sign on த or ற.
_ta(20, "t", "இருபத்")
_ta(30, "t", "முப்பத்")
_ta(40, "t", "நாற்பத்", "நாப்பத்")
_ta(50, "t", "ஐம்பத்", "அம்பத்")
_ta(60, "t", "அறுபத்")
_ta(70, "t", "எழுபத்")
_ta(80, "t", "எண்பத்")
_ta(90, "t", "தொண்ணூற்")
_ta(100, "h", "நூற்", "நூத்")
_ta(200, "h", "இருநூற்", "இருநூத்")
_ta(300, "h", "முந்நூற்", "முன்னூற்")
_ta(400, "h", "நானூற்")
_ta(500, "h", "ஐநூற்", "அஞ்ஞூறு", "அஞ்சூறு")
_ta(600, "h", "அறுநூற்")
_ta(700, "h", "எழுநூற்")
_ta(800, "h", "எண்ணூற்")
_ta(1e3, "m", "ஆயிரத்", "ாயிரத்")
_ta(1e5, "m", "லட்சத்")
_VOWEL_SIGNS = {"அ": "", "ஆ": "ா", "இ": "ி", "ஈ": "ீ", "உ": "ு", "ஊ": "ூ", "எ": "ெ", "ஏ": "ே",
                "ஐ": "ை", "ஒ": "ொ", "ஓ": "ோ"}  # fmt: skip
for _form, (_val, _kind) in list(_TA_FORMS.items()):
    if _form[:1] in _VOWEL_SIGNS and _kind in ("u", "t", "h", "fx") and _form not in ("ஒரு", "ஓர்"):
        for _c in ("த", "ற"):
            _TA_FORMS.setdefault(_c + _VOWEL_SIGNS[_form[0]] + _form[1:], (_val, _kind))
_TA_SORTED = sorted(_TA_FORMS, key=len, reverse=True)
# What may follow a Tamil number inside one word: case endings, ordinals, "and".
_TA_SUFFIXES = sorted(
    (
        "க்கு", "கு", "க்கும்", "ுக்கு", "த்துக்கு", "ம்", "உம்", "ும்", "ல", "ல்ல", "ில்", "ிலே", "ில",
        "ிலிருந்து", "லிருந்து", "ல்லிருந்து", "ாம்", "ஆம்", "வது", "ாவது", "ஆவது", "ை", "ஐ", "ா",
        "க்குள்", "க்குள்ள", "க்குள்ளே", "ுக்குள்ள", "ோட", "ஓட", "ோடு", "ுக்கும்", "க்கா",
        "ு", "த்துல", "த்தில்", "த்தை", "த்த", "ரூபாய்", "ரூபா",
    ),
    key=len,
    reverse=True,
)  # fmt: skip

_CURRENCY_BEFORE = {"₹", "rs", "inr", "रु", "रू"}
_CURRENCY_AFTER = (
    "rupees",
    "rupee",
    "rs",
    "inr",
    "ரூபாய்",
    "ரூபா",
    "ரூ",
    "रुपये",
    "रुपए",
    "रुपया",
    "रुपयों",
    "रु",
)
_PERCENT = (
    "%",
    "percent",
    "சதவீதம்",
    "சதவிகிதம்",
    "प्रतिशत",
    "फीसदी",
    "फ़ीसदी",
    "पर्सेंट",
    "परसेंट",
    "பர்சன்ட்",
)

# canonical unit -> words (Latin words match exactly or plural; Tamil/Hindi as prefixes)
_UNITS = {
    "units": ("unit", "units", "யூனிட", "यूनिट"),
    "pieces": ("piece", "pieces", "pcs", "pc", "nos", "பீஸ்", "पीस"),
    "boxes": ("box", "boxes", "பெட்டி", "பாக்ஸ", "डिब्बे", "डिब्बा", "डिब्बों", "बॉक्स"),
    "cartons": ("carton", "cartons", "கார்ட்டன்", "कार्टन"),
    "pallets": ("pallet", "pallets", "பேலட்", "பாலட்", "पैलेट"),
    "bags": ("bag", "bags", "sack", "sacks", "மூட்டை", "बोरी", "बोरे", "बैग"),
    "kg": ("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms", "கிலோ", "किलो"),
    "tonnes": ("tonne", "tonnes", "ton", "tons", "டன்", "टन"),
    "mm": ("mm", "millimetre", "millimetres", "millimeter", "millimeters", "மில்லிமீட்டர்", "मिलीमीटर"),
    "m": ("metre", "metres", "meter", "meters", "மீட்டர்", "मीटर"),
    "ft": ("ft", "feet", "foot", "அடி", "फुट", "फ़ुट"),
    "litres": ("litre", "litres", "liter", "liters", "லிட்டர்", "लीटर"),
    "trucks": ("truck", "trucks", "lorry", "lorries", "லாரி", "ட்ரக்", "ट्रक"),
    "days": ("day", "days", "நாள்", "நாட்கள்", "दिन"),
    "hours": ("hour", "hours", "hrs", "घंटे", "घंटा"),
    "weeks": ("week", "weeks", "வாரம்", "हफ्ते", "हफ़्ते", "सप्ताह"),
    "months": ("month", "months", "மாதம்", "மாசம்", "महीने", "महीना"),
    "workers": ("worker", "workers", "people", "ஆட்கள்", "ஆளுங்க", "मजदूर", "लोग"),
}  # fmt: skip

_MONTHS = {
    1: ("january", "jan", "ஜனவரி", "जनवरी"),
    2: ("february", "feb", "பிப்ரவரி", "फरवरी", "फ़रवरी"),
    3: ("march", "mar", "மார்ச்", "मार्च"),
    4: ("april", "apr", "ஏப்ரல்", "अप्रैल"),
    5: ("may", "மே", "मई"),
    6: ("june", "jun", "ஜூன்", "जून"),
    7: ("july", "jul", "ஜூலை", "जुलाई"),
    8: ("august", "aug", "ஆகஸ்ட்", "अगस्त"),
    9: ("september", "sep", "sept", "செப்டம்பர்", "सितंबर", "सितम्बर"),
    10: ("october", "oct", "அக்டோபர்", "अक्टूबर", "अक्तूबर"),
    11: ("november", "nov", "நவம்பர்", "नवंबर", "नवम्बर"),
    12: ("december", "dec", "டிசம்பர்", "दिसंबर", "दिसम्बर"),
}
_WEEKDAYS = {
    0: ("monday", "திங்கள்", "सोमवार"),
    1: ("tuesday", "செவ்வாய்", "मंगलवार"),
    2: ("wednesday", "புதன்", "बुधवार"),
    3: ("thursday", "வியாழன்", "வியாழக்கிழமை", "गुरुवार", "बृहस्पतिवार", "वीरवार"),
    4: ("friday", "வெள்ளி", "शुक्रवार"),
    5: ("saturday", "சனி", "शनिवार"),
    6: ("sunday", "ஞாயிறு", "ஞாயிற்று", "रविवार", "इतवार"),
}
_TA_DAY_WORD = "கிழமை"  # Tamil weekday names need it (வெள்ளி alone is "silver")
_RELATIVE = {
    "today": (0,), "tonight": (0,), "tomorrow": (1,), "yesterday": (-1,),
    "இன்று": (0,), "இன்னைக்கு": (0,), "இன்னிக்கு": (0,), "இன்றைக்கு": (0,),
    "நாளை": (1,), "நாளைக்கு": (1,), "நாளைக்குள்ள": (1,), "நேற்று": (-1,), "நேத்து": (-1,),
    "நாளன்னைக்கு": (2,), "நாளன்னிக்கு": (2,),
    "आज": (0,), "कल": (1, -1), "परसों": (2, -2),
}  # fmt: skip
_TIME_AFTER = ("மணி", "बजे", "बजकर", "oclock")
_DURATION_AFTER = ("நேரம்",)  # மணி நேரம் = hours (a duration, not a time)
_AM_WORDS = ("am", "morning", "காலை", "सुबह")
_PM_WORDS = ("pm", "evening", "night", "afternoon", "மாலை", "சாயங்காலம்", "இரவு", "ராத்திரி",
             "மதியம்", "शाम", "रात", "दोपहर")  # fmt: skip
_GLUE = {
    "per",
    "each",
    "a",
    "an",
    "the",
    "of",
    "to",
    "by",
    "for",
    "from",
    "in",
    "on",
    "at",
    "and",
    "or",
}
_DATE_WORDS = ("தேதி", "तारीख", "तारीख़", "date")

_DIGITS = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")
_TOKEN = re.compile(
    r"(?P<num>\d[\d,]*(?:\.\d+)?)|(?P<sym>[₹%:/])"
    r"|(?P<word>[^\s\d,.!?;:()\[\]{}\"'“”‘’/\\\-–—₹%।|]+)"
)
_JOIN_GAP = re.compile(r"[\s\-–]*")


def _norm_word(w: str) -> str:
    return w.casefold().replace("\u093c", "").replace("ँ", "ं")


@dataclass
class _Tok:
    text: str
    start: int
    end: int
    kind: str  # num | sym | word
    norm: str = ""


def _tokenize(text: str) -> list[_Tok]:
    toks = []
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup or "word"
        raw = m.group(0)
        start = m.start()
        if kind == "num":
            raw = raw.rstrip(",")
        toks.append(_Tok(raw, start, start + len(raw), kind, _norm_word(raw)))
    return toks


def _prep(text: str) -> str:
    """Same-length rewrites, so spans still point into the original text."""
    text = text.translate(_DIGITS)
    text = re.sub(r"(?i)\ba\.m\.", "am  ", text)
    text = re.sub(r"(?i)\bp\.m\.", "pm  ", text)
    text = re.sub(r"(?i)\bo['’]clock", "oclock ", text)
    text = re.sub(r"(?i)\brs\.", "rs ", text)
    return text


# ---- number words ----


def _ta_parts(word: str) -> list[tuple[float, str]] | None:
    """Split one Tamil word into number parts, allowing a case ending at the end."""
    parts: list[tuple[float, str]] = []
    pos = 0
    while pos < len(word):
        for form in _TA_SORTED:
            if word.startswith(form, pos):
                parts.append(_TA_FORMS[form])
                pos += len(form)
                break
        else:
            break
    if not parts:
        return None
    rest = word[pos:]
    if rest and not any(rest == s for s in _TA_SUFFIXES):
        return None
    return parts


def _word_parts(tok: _Tok, nxt: _Tok | None) -> list[tuple[float, str]] | None:
    w = tok.norm
    if w in _EN_UNITS:
        return [(_EN_UNITS[w], "u")]
    if w in _EN_TEENS:
        return [(_EN_TEENS[w], "teen")]
    if w in _EN_TENS:
        return [(_EN_TENS[w], "t")]
    if w == "hundred":
        return [(100, "x100")]
    if w == "सौ":
        return [(100, "x100")]
    if w in _MULT:
        return [(_MULT[w], "m")]
    if w in ("a", "an") and nxt is not None and nxt.norm in (*_MULT, "hundred"):
        return [(1, "u")]
    if w == "half":
        return [(0.5, "half")]
    if w in _HI_FIXED:
        return [(_HI_FIXED[w], "fx")]
    if w in _HI_MOD:
        return [(_HI_MOD[w], "mod")]
    hi = _HI_INDEX.get(w)
    if hi is not None:
        return [(hi, "u" if hi < 10 else "teen")]  # Hindi 11-99 are single words
    if "\u0b80" <= w[:1] <= "\u0bff":
        return _ta_parts(tok.text)
    return None


_HI_INDEX = {_norm_word(w): i for i, w in enumerate(_HI_NUMBERS)}
_HI_INDEX.update({_norm_word(k): v for k, v in _HI_EXTRA.items()})


def _parse_digits(raw: str) -> float | None:
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


@dataclass
class _Num:
    value: float
    start_tok: int
    end_tok: int  # exclusive
    words: bool
    raw: str = ""  # the digit string, when one digit token


def _fits(cur: float, have: bool, kind: str) -> bool:
    if not have:
        return True
    if kind == "d":
        return cur == 0
    if kind in ("u", "fx"):
        return cur % 10 == 0
    if kind in ("teen", "t"):
        return cur % 100 == 0
    if kind == "h":
        return cur % 1000 == 0
    return True


def _numbers(toks: list[_Tok], text: str) -> list[_Num]:
    out: list[_Num] = []
    total = cur = 0.0
    have = False
    words_only = True
    first = last = -1
    mod = 0.0
    raw = ""

    def flush():
        nonlocal total, cur, have, words_only, first, mod, raw
        if have:
            out.append(_Num(total + cur, first, last + 1, words_only, raw))
        total = cur = 0.0
        have = False
        words_only = True
        first = -1
        mod = 0.0
        raw = ""

    prev_end = None
    skip = -1
    for i, tok in enumerate(toks):
        if i == skip:
            continue
        if tok.kind == "word" and tok.norm == "point" and have and i + 1 < len(toks):
            digit = _word_parts(toks[i + 1], None)
            if digit and len(digit) == 1 and digit[0][1] == "u" and cur == int(cur):
                cur += digit[0][0] / 10  # "two point five"
                last, skip, prev_end = i + 1, i + 1, toks[i + 1].end
                continue
        if tok.kind == "word" and tok.norm == "and" and have and i + 1 < len(toks):
            nxt = toks[i + 1]
            if nxt.norm in ("a", "half") or _word_parts(nxt, None):
                prev_end = tok.end
                continue
        if tok.kind == "word" and tok.norm == "a" and have and i + 1 < len(toks):
            if toks[i + 1].norm == "half":
                prev_end = tok.end
                continue
        if (
            tok.kind == "num"
            and tok.start
            and text[tok.start - 1].isascii()
            and text[tok.start - 1].isalpha()
        ):
            flush()  # part of a code like "XQ2" or "A12", not a quantity
            prev_end = None
            continue
        if tok.kind == "num":
            parts = [(_parse_digits(tok.text), "d")]
            if parts[0][0] is None:
                flush()
                prev_end = None
                continue
        elif tok.kind == "word":
            parts = _word_parts(tok, toks[i + 1] if i + 1 < len(toks) else None)
        else:
            parts = None
        if not parts:
            flush()
            prev_end = None
            continue
        if have and prev_end is not None and not _JOIN_GAP.fullmatch(text[prev_end : tok.start]):
            flush()
        for value, kind in parts:
            if kind == "mod":
                flush()
                mod = value
                first = i if first < 0 else first
                continue
            if kind in ("u", "teen", "t", "h", "fx", "d"):
                v = value + mod if mod else value
                if mod and kind in ("u", "teen", "t"):
                    mod = 0.0
                if not _fits(cur, have, kind):
                    flush()
                cur += v
            elif kind == "x100":
                cur = (cur or 1) * 100
            elif kind == "m":
                if not have and first < 0:
                    cur = 1  # "lakh" alone, or "ஆயிரத்து..." = one thousand...
                total += (cur or 1) * value
                cur = 0.0
            elif kind == "half":
                if not have:
                    cur = 0.0
                cur += 0.5
            if first < 0:
                first = i
            have = True
            last = i
            if kind == "d":
                words_only = False
                raw = tok.text if raw == "" else "#"
        prev_end = tok.end
    flush()
    return out


# ---- classify each number, and find dates and times said in words ----


def _is_unit(tok: _Tok) -> str:
    w = tok.norm
    for unit, words in _UNITS.items():
        for word in words:
            if w == word or (not word.isascii() and w.startswith(word)):
                return unit
            if word.isascii() and len(word) > 3 and w == word + "s":
                return unit
    return ""


def _month(tok: _Tok) -> int:
    w = tok.norm
    for m, words in _MONTHS.items():
        for word in words:
            if w == word or (not word.isascii() and len(word) > 2 and w.startswith(word)):
                return m
    return 0


def _weekday(toks: list[_Tok], i: int) -> int | None:
    w = toks[i].norm
    for d, words in _WEEKDAYS.items():
        for word in words:
            if word.isascii():
                if w == word or (w == word[:3] and w in ("tue", "wed", "thu", "fri")):
                    return d
            elif w.startswith(word):
                if "\u0b80" <= word[0] <= "\u0bff":
                    rest = w[len(word) :]
                    nxt = toks[i + 1].norm if i + 1 < len(toks) else ""
                    if _TA_DAY_WORD in rest or nxt.startswith(_TA_DAY_WORD) or word == "வியாழக்கிழமை":
                        return d
                    continue
                return d
    return None


def _starts(tok: _Tok | None, words) -> bool:
    if tok is None:
        return False
    return any(tok.norm == w or (not w.isascii() and tok.norm.startswith(w)) for w in words)


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _resolve_day_month(day: int, month: int, today: date, year: int | None = None) -> date | None:
    if year is not None:
        if year < 100:
            year += 2000
        return _safe_date(year, month, day)
    d = _safe_date(today.year, month, day)
    if d is not None and d < today - timedelta(days=7):
        d = _safe_date(today.year + 1, month, day)
    return d


def extract(text: str, lang: str = "en", today: date | None = None) -> list[Value]:
    """Every number, price, quantity, date and time in `text`, in order."""
    today = today or date.today()
    prepped = _prep(text or "")
    toks = _tokenize(prepped)
    nums = _numbers(toks, prepped)
    used: set[int] = set()
    values: list[Value] = []

    def tok_at(j: int) -> _Tok | None:
        return toks[j] if 0 <= j < len(toks) else None

    def span(a: int, b: int) -> tuple[int, int, str]:
        s, e = toks[a].start, toks[b - 1].end
        return s, e, text[s:e]

    for n in nums:
        a, b = n.start_tok, n.end_tok
        if any(j in used for j in range(a, b)):
            continue
        nxt, prv = tok_at(b), tok_at(a - 1)
        kind, unit, ampm, value = "number", "", "", n.value
        consumed_to, consumed_from = b, a
        # ordinal suffix (15th)
        if nxt is not None and nxt.norm in _ORDINAL_SUFFIX and nxt.start == toks[b - 1].end:
            consumed_to = b + 1
            nxt = tok_at(consumed_to)
        # time: 10:30 / 10.30 am / 10 am / பத்து மணி / दस बजे
        if nxt is not None and nxt.text == ":" and tok_at(consumed_to + 1) is not None:
            mm_tok = tok_at(consumed_to + 1)
            if (
                mm_tok.kind == "num"
                and len(mm_tok.text) == 2
                and n.value < 24
                and n.value == int(n.value)
            ):
                minute = int(mm_tok.text)
                end = consumed_to + 2
                ap = tok_at(end)
                if ap is not None and ap.norm in ("am", "pm"):
                    ampm, end = ap.norm, end + 1
                if minute < 60:
                    s, e, t = span(a, end)
                    values.append(_time(int(n.value), minute, ampm, t, s, e, prv))
                    used.update(range(a, end))
                    continue
        if nxt is not None and nxt.norm in ("am", "pm") and n.value <= 12:
            hour, minute = _hour_minute(n)
            s, e, t = span(a, consumed_to + 1)
            values.append(_time(hour, minute, nxt.norm, t, s, e, prv))
            used.update(range(a, consumed_to + 1))
            continue
        if (
            nxt is not None and nxt.norm == "in" and tok_at(consumed_to + 1) is not None
            and tok_at(consumed_to + 1).norm == "the" and n.value <= 12
            and _starts(tok_at(consumed_to + 2), ("morning", "evening", "afternoon"))
        ):  # fmt: skip
            hour, minute = _hour_minute(n)
            ap = "am" if tok_at(consumed_to + 2).norm == "morning" else "pm"
            s, e, t = span(a, consumed_to + 3)
            values.append(_time(hour, minute, ap, t, s, e, None))
            used.update(range(a, consumed_to + 3))
            continue
        if _starts(nxt, _TIME_AFTER) and n.value <= 24:
            after = tok_at(consumed_to + 1)
            if not _starts(after, _DURATION_AFTER):
                hour, minute = _hour_minute(n)
                end = consumed_to + 1
                if nxt.norm == "बजकर" and after is not None:  # दस बजकर तीस मिनट
                    m2 = [x for x in nums if x.start_tok == consumed_to + 1]
                    if m2 and m2[0].value < 60:
                        minute = int(m2[0].value)
                        end = m2[0].end_tok + (
                            1 if _starts(tok_at(m2[0].end_tok), ("मिनट",)) else 0
                        )
                s, e, t = span(a, end)
                values.append(_time(hour, minute, "", t, s, e, prv))
                used.update(range(a, end))
                continue
            kind, unit = "quantity", "hours"
            consumed_to += 2
        # dates: 15 January / January 15 / 15/01/2027 / 15-ஆம் தேதி
        if kind == "number" and n.value == int(n.value) and 1 <= n.value <= 31:
            day = int(n.value)
            month_after = _month(nxt) if nxt is not None else 0
            month_before = _month(prv) if prv is not None else 0
            if nxt is not None and nxt.text == "/" and tok_at(consumed_to + 1) is not None:
                mt = tok_at(consumed_to + 1)
                if mt.kind == "num" and mt.text.isdigit() and 1 <= int(mt.text) <= 12:
                    end = consumed_to + 2
                    year = None
                    if tok_at(end) is not None and tok_at(end).text == "/" and tok_at(end + 1):
                        yt = tok_at(end + 1)
                        if yt.kind == "num" and yt.text.isdigit() and len(yt.text) in (2, 4):
                            year, end = int(yt.text), end + 2
                    d = _resolve_day_month(day, int(mt.text), today, year)
                    if d:
                        s, e, t = span(a, end)
                        values.append(Value("date", d.isoformat(), text=t, start=s, end=e))
                        used.update(range(a, end))
                        continue
            if month_after or month_before:
                month = month_after or month_before
                start = a if month_after else a - 1
                end = consumed_to + 1 if month_after else consumed_to
                # optional ordinal after "January 15" and a year
                if tok_at(end) is not None and tok_at(end).norm in _ORDINAL_SUFFIX:
                    end += 1
                year = None
                yt = tok_at(end)
                if yt is not None and yt.kind == "num" and yt.text.isdigit() and len(yt.text) == 4:
                    year, end = int(yt.text), end + 1
                d = _resolve_day_month(day, month, today, year)
                if d:
                    s, e, t = span(start, end)
                    values.append(Value("date", d.isoformat(), text=t, start=s, end=e))
                    used.update(range(start, end))
                    continue
            if _starts(nxt, ("ஆம்", "ம்", "ஆவது")) and _starts(tok_at(consumed_to + 1), _DATE_WORDS):
                consumed_to += 1
                nxt = tok_at(consumed_to)
            if _starts(nxt, _DATE_WORDS):
                d = _safe_date(today.year, today.month, day)
                if d is not None and d < today:
                    m2 = today.month % 12 + 1
                    d = _safe_date(today.year + (today.month == 12), m2, day)
                if d:
                    s, e, t = span(a, consumed_to + 1)
                    values.append(Value("date", d.isoformat(), text=t, start=s, end=e))
                    used.update(range(a, consumed_to + 1))
                    continue
        # price, percent, unit
        if kind == "number":
            if prv is not None and prv.norm in _CURRENCY_BEFORE:
                kind, consumed_from = "money", a - 1
            elif nxt is not None and _starts(nxt, _CURRENCY_AFTER):
                kind, consumed_to = "money", consumed_to + 1
            elif nxt is not None and _starts(nxt, _PERCENT):
                kind, consumed_to = "percent", consumed_to + 1
            elif (
                nxt is not None
                and nxt.norm == "per"
                and _starts(tok_at(consumed_to + 1), ("cent",))
            ):
                kind, consumed_to = "percent", consumed_to + 2
            else:
                u = _is_unit(nxt) if nxt is not None else ""
                skip = tok_at(consumed_to + 1)
                if (
                    not u
                    and nxt is not None
                    and nxt.kind == "word"
                    and nxt.norm.isascii()
                    and nxt.norm not in _GLUE
                ):
                    if skip is not None and skip.kind == "word" and _is_unit(skip):
                        u = _is_unit(skip)  # "1,200 cotton units"
                        consumed_to += 1
                if u:
                    kind, unit, consumed_to = "quantity", u, consumed_to + 1
        if n.words and value < 10 and kind == "number":
            continue  # "one", "ஒரு", "एक": usually an article, not a number
        s, e, t = span(consumed_from, consumed_to)
        values.append(Value(kind, value, unit, t, s, e, words=n.words,
                            nstart=toks[a].start, nend=toks[b - 1].end))  # fmt: skip
        used.update(range(consumed_from, consumed_to))

    # dates said in words: today, tomorrow, Friday, நாளைக்கு, कल, परसों
    i = 0
    while i < len(toks):
        if i in used:
            i += 1
            continue
        tok = toks[i]
        if tok.kind != "word":
            i += 1
            continue
        w = tok.norm
        if w == "day" and tok_at(i + 1) and tok_at(i + 1).norm == "after" and tok_at(i + 2):
            if tok_at(i + 2).norm == "tomorrow":
                values.append(_rel(today, (2,), text, tok, toks[i + 2]))
                used.update(range(i, i + 3))
                i += 3
                continue
        if w == "this" and _starts(tok_at(i + 1), ("morning", "evening", "afternoon")):
            values.append(_rel(today, (0,), text, tok, toks[i + 1]))
            used.update((i, i + 1))
            i += 2
            continue
        if (
            w.startswith("நாளை")
            and _starts(tok_at(i + 1), ("அடுத்த",))
            and _starts(tok_at(i + 2), ("நாள்",))
        ):
            values.append(_rel(today, (2,), text, tok, toks[i + 2]))
            used.update((i, i + 1, i + 2))
            i += 3
            continue
        if w.startswith("நாளை") and _starts(tok_at(i + 1), ("மறுநாள்", "அப்புறம்")):
            values.append(_rel(today, (2,), text, tok, toks[i + 1]))
            used.update((i, i + 1))
            i += 2
            continue
        rel = _RELATIVE.get(w)
        if rel is None:
            for key, offsets in _RELATIVE.items():
                if (
                    not key.isascii()
                    and len(key) >= 3
                    and w.startswith(key)
                    and "\u0b80" <= key[0] <= "\u0bff"
                ):
                    rel = offsets
                    break
        if rel is not None:
            values.append(_rel(today, rel, text, tok, tok))
            used.add(i)
            i += 1
            continue
        wd = _weekday(toks, i)
        if wd is not None:
            ahead = (wd - today.weekday()) % 7 or 7
            d = today + timedelta(days=ahead)
            end_tok = (
                toks[i + 1]
                if tok_at(i + 1) and tok_at(i + 1).norm.startswith(_TA_DAY_WORD)
                else tok
            )
            values.append(Value("date", d.isoformat(), text=text[tok.start : end_tok.end],
                                start=tok.start, end=end_tok.end))  # fmt: skip
            used.add(i)
            i += 1
            continue
        i += 1

    values.sort(key=lambda v: v.start)
    return _dedupe_dates(values)


def _dedupe_dates(values: list[Value]) -> list[Value]:
    """ "Friday, 25 December" names one date twice: keep the more exact one."""
    out: list[Value] = []
    for v in values:
        if v.kind == "date" and any(o.kind == "date" and o.value == v.value for o in out):
            continue
        out.append(v)
    return out


def _hour_minute(n: _Num) -> tuple[int, int]:
    if n.raw and "." in n.raw:  # 10.30 am
        h, _, m = n.raw.partition(".")
        if m.isdigit() and len(m) == 2:
            return int(h), int(m)
    hour = int(n.value)
    minute = round((n.value - hour) * 60)  # பத்தரை = 10.5 -> 10:30
    return hour, minute


def _time(hour: int, minute: int, ampm: str, text: str, s: int, e: int, prv: _Tok | None) -> Value:
    if not ampm and prv is not None:
        if _starts(prv, _AM_WORDS):
            ampm = "am"
        elif _starts(prv, _PM_WORDS):
            ampm = "pm"
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    return Value("time", f"{hour:02d}:{minute:02d}", text=text, start=s, end=e, ampm=ampm)


def _rel(today: date, offsets: tuple[int, ...], text: str, a: _Tok, b: _Tok) -> Value:
    days = [(today + timedelta(days=o)).isoformat() for o in offsets]
    return Value("date", days[0], text=text[a.start : b.end], start=a.start, end=b.end,
                 alts=tuple(days[1:]))  # fmt: skip


def _date_display(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    out = d.strftime("%a, %d %b").replace(" 0", " ")
    if d.year != date.today().year:
        out += f" {d.year}"
    return out


def _time_display(hhmm: str, ampm: str) -> str:
    h, _, m = hhmm.partition(":")
    hour = int(h)
    if not ampm and hour < 13:
        return f"{hour}:{m}"
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour % 12 or 12}:{m} {suffix}"


# ---- cross-check ----


def significant(v: Value) -> bool:
    """Worth checking: prices, percentages, dates, times and numbers of 10 or more."""
    if v.kind in ("money", "percent", "date", "time"):
        return True
    return float(v.value) >= 10


def same(a: Value, b: Value) -> bool:
    if a.numeric and b.numeric:
        return abs(float(a.value) - float(b.value)) < 1e-6
    if a.kind == "date" and b.kind == "date":
        return bool({a.value, *a.alts} & {b.value, *b.alts})
    if a.kind == "time" and b.kind == "time":
        ha, ma = str(a.value).split(":")
        hb, mb = str(b.value).split(":")
        if ma != mb:
            return False
        if a.ampm and b.ampm:
            return ha == hb
        return int(ha) % 12 == int(hb) % 12
    return False


def _family(v: Value) -> str:
    return "n" if v.numeric else v.kind


def cross_check(source: list[Value], target: list[Value]) -> list[dict]:
    """Values the translation changed or lost (or added): [{source, target}] displays."""
    src = [v for v in source if significant(v)]
    tgt = [v for v in target if significant(v)]
    left = list(tgt)
    missing: list[Value] = []
    for v in src:
        match = next((t for t in left if same(v, t)), None)
        if match is None:
            missing.append(v)
        else:
            left.remove(match)
    out = []
    for v in missing:
        other = next((t for t in left if _family(t) == _family(v)), None)
        if other is not None:
            left.remove(other)
        out.append({"source": v.display, "target": other.display if other else None,
                    "target_text": other.text if other else None})  # fmt: skip
    for t in left:
        out.append({"source": None, "target": t.display, "target_text": t.text})
    return out


def analyze(
    source: str, source_lang: str, target: str, target_lang: str, today: date | None = None
) -> dict:
    """Numbers in a turn: both sides, and anything that didn't survive translation."""
    src = extract(source, source_lang, today)
    tgt = extract(target, target_lang, today)
    return {
        "source": [v.as_dict() for v in src],
        "target": [v.as_dict() for v in tgt],
        "mismatch": cross_check(src, tgt) if source and target else [],
        "_source_values": src,
        "_target_values": tgt,
    }


def public(numbers: dict) -> dict:
    """The JSON-able part of analyze()'s result (drops the Value objects)."""
    return {k: v for k, v in numbers.items() if not k.startswith("_")}


def digits_for_translation(text: str, lang: str, today: date | None = None) -> str:
    """Write spoken-out numbers as digits before translating.

    In the Phase 5 test set, every number Sarvam Translate got wrong had been said
    in words ("ஐந்து லட்சத்து எண்பத்து இரண்டாயிரம்" came back as "five lakh eighty
    thousand"). Digits came through unchanged. So numbers of 10 or more said in
    words are rewritten as digits (Indian grouping) first. A Tamil case ending
    stays attached with a hyphen, as Sarvam writes it ("10-க்கு").
    """
    if not text:
        return text
    out, pos = [], 0
    for v in extract(text, lang, today):
        if not (v.words and v.numeric and float(v.value) >= 10 and v.nend > v.nstart):
            continue
        number = indian(v.value)
        last_word = text[v.nstart : v.nend].split()[-1] if text[v.nstart : v.nend].split() else ""
        suffix = _ta_suffix(last_word) if "\u0b80" <= last_word[:1] <= "\u0bff" else ""
        out.append(text[pos : v.nstart])
        out.append(number + (f"-{suffix}" if suffix else ""))
        pos = v.nend
    out.append(text[pos:])
    return "".join(out)


def _ta_suffix(word: str) -> str:
    """The case ending after a Tamil number word ("பத்துக்கு" -> "க்கு")."""
    pos = 0
    while pos < len(word):
        for form in _TA_SORTED:
            if word.startswith(form, pos):
                pos += len(form)
                break
        else:
            break
    rest = word[pos:]
    return rest if rest in _TA_SUFFIXES and rest not in ("ு", "ம்", "உம்", "ும்") else ""
