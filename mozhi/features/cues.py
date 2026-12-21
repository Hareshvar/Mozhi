"""Sounds Mozhi plays into the call (Architecture.md §6.3).

The "Translating…" tone: a short, soft pip played into `CABLE Input` when the
host stops talking, so the other person (who can't see Mozhi's screen) knows a
translation is on the way. It can be turned off in Settings.
"""

from __future__ import annotations

import numpy as np

TONE_S = 0.15
TONE_HZ = 660.0
TONE_LEVEL = 0.06  # about -24 dBFS: soft, under the voice level


def translating_tone(samplerate: int, seconds: float = TONE_S) -> np.ndarray:
    """A sine pip with a smooth (Hann) rise and fall, so it never clicks."""
    n = int(samplerate * seconds)
    t = np.arange(n) / samplerate
    return (np.sin(2 * np.pi * TONE_HZ * t) * np.hanning(n) * TONE_LEVEL).astype(np.float32)


# ---- lines Mozhi speaks into the call, in the other person's language ----

# The consent line (F22, Architecture.md §6.4): played once, when the other person
# is first heard (Edge-cases LIFE-09), so they know a translator is on the call.
CONSENT_LINE = {
    "en": "Hello. This call is being translated by Mozhi, an AI translator. "
    "Please pause after each sentence so the translation can play.",
    "ta": "வணக்கம். இந்த அழைப்பை மொழி என்ற AI மொழிபெயர்ப்பாளர் மொழிபெயர்க்கிறது. "
    "ஒவ்வொரு வாக்கியத்துக்கும் பிறகு கொஞ்சம் நிறுத்துங்கள்.",
    "hi": "नमस्ते। इस कॉल का अनुवाद Mozhi नाम का AI अनुवादक कर रहा है। "
    "कृपया हर वाक्य के बाद थोड़ा रुकिए, ताकि अनुवाद सुनाई दे सके।",
}

# "Repeat" on a read-back card (F11): asks the other person to say the number again.
REPEAT_REQUEST = {
    "en": "Sorry, could you please repeat that number?",
    "ta": "மன்னிக்கவும், அந்த எண்ணை இன்னொரு முறை சொல்ல முடியுமா?",
    "hi": "माफ़ कीजिए, क्या आप वह संख्या दोबारा बता सकते हैं?",
}

# Appended to the host's translated sentence when it carries a number (F11):
# "1,200 units, Friday — சரியா?"
CONFIRM_QUESTION = {"en": "is that correct?", "ta": "சரியா?", "hi": "सही है?"}


def confirmation_question(spans: list[str], lang: str) -> str:
    if not spans:
        return ""
    return f"{', '.join(spans)}, {CONFIRM_QUESTION.get(lang, CONFIRM_QUESTION['en'])}"
