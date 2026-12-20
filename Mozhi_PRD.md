# Mozhi — Product Requirements Document

Dec 19, 2026 · @Hareshvar G

## Overview

Mozhi is a desktop app that translates voice calls live between English, Hindi and Tamil, inside any call app (Google Meet, Zoom, Teams, WhatsApp Desktop). Only one side installs it. You speak English, the other person hears Tamil; they reply in Tamil, you hear English.

**Name:** *Mozhi* (மொழி) means “language” in Tamil.

**Status:** MVP planning, PM portfolio project.

**Why this language set:** English, Hindi and Tamil are the MVP so the product can be demoed and judged by people who speak these languages. The same pipeline extends to English ↔ Mandarin in v2, the original pain point (calls with Chinese vendors).

**MVP in one line:** turn-based, two-way voice translation for English ↔ Tamil and English ↔ Hindi on Windows/Mac, with live captions and an after-call summary.

## Problem statement

Teams lose time, accuracy and independence on calls where the two sides don’t share a comfortable language.

**Where it came from:** In a supply chain design team, calls with Chinese vendors needed a translator borrowed from the vendor’s own sales team. The same pattern shows up in India: a Bangalore-based design or automation team talking to site supervisors, contractors, transporters and local vendors who are more comfortable in Tamil or Hindi than in English.

**What goes wrong today:**

- **Dependence on a middleman.** Someone has to be found and scheduled to translate, often from the other company. Their translation may lean toward their side.
- **Slow calls.** Every point is said twice, and side conversations in the other language are lost.
- **Costly mistakes on numbers.** Quantities, prices, dimensions and dates get misheard or mistranslated. These turn into wrong orders, rework or delays.
- **The less fluent side stays quiet.** People who aren’t comfortable in English share less, so problems on the ground surface late.
- **No record.** After the call there is no clear note of what was agreed, in either language.

**Why existing options fall short for this user:**

- Built-in translation in Meet, Teams and Zoom only works inside that one platform and often needs a paid plan on the organiser’s side.
- Caption-only tools make the other person read, which is hard on a phone or on a site.
- General translation apps aren’t tuned for Indian accents, Hinglish/Tanglish code-mixing or operations vocabulary (SKU, MHE, PO, dock, rack).

## Target users

The primary user is a corporate employee on a laptop who speaks English and needs to talk with someone more comfortable in Tamil or Hindi.

| Persona | Who they are | Speaks | Device on the call | What they need |
| --- | --- | --- | --- | --- |
| **Arjun, the host (primary)** | Assistant Manager in a supply chain design team, Bangalore | English, basic Hindi, no Tamil | Windows or Mac laptop, headphones | Run vendor and site calls without borrowing a translator; get numbers and commitments right |
| **Murugan, the site supervisor (secondary)** | Warehouse or construction site supervisor in Tamil Nadu | Tamil, some English words | Android phone, joins via Meet or WhatsApp | Explain issues in his own language without feeling slow or judged |
| **Ramesh, the vendor (secondary)** | Owner of a small racking or fabrication vendor in North India | Hindi, Hinglish | Phone or laptop on Meet/Zoom | Understand the requirement and confirm quantities and dates clearly |

**Key insight:** only the host is willing to install software. The other side must be able to join the call exactly as they do today.

**Who it’s not for (MVP):** large multilingual meetings (5+ languages), live events and webinars, in-person conversations, and normal mobile phone calls.

## Goals and non-goals

The MVP proves that a one-sided install can make a two-language call work smoothly enough to replace a human translator for routine calls.

**Goals**

1. Two-way voice translation for English ↔ Tamil and English ↔ Hindi on any desktop call app.
2. Nothing installed or changed on the other person’s side.
3. Numbers, units and dates come through correctly, with a read-back for confirmation.
4. A summary of commitments after every call, in both languages.
5. A working demo and case study for a PM portfolio.

**Non-goals (MVP)**

- Mandarin and other languages (planned for v2)
- Translating regular mobile phone calls
- Simultaneous translation while the speaker is still talking (MVP is turn-based)
- Meetings with more than two languages at once
- Cloning the speaker’s own voice
- Storing call recordings in the cloud

## User stories

Each story is written from the host’s side unless marked otherwise.

| # | As a… | I want to… | So that… |
| --- | --- | --- | --- |
| 1 | Host | speak English and have the other person hear Tamil or Hindi | I don’t need a translator on the call |
| 2 | Host | hear the other person’s Tamil or Hindi in English | I understand them without asking them to switch |
| 3 | Other side | join the call the usual way with nothing to install | the call feels normal to me |
| 4 | Host | use Mozhi on Meet, Zoom, Teams or WhatsApp Desktop | I don’t depend on what the other side uses |
| 5 | Host | see live captions in both languages | I can catch a wrong translation straight away |
| 6 | Host | have quantities, prices and dates read back | number mistakes are caught on the call |
| 7 | Host | add words that must not be translated (SKU, MHE, vendor names) | technical terms stay correct |
| 8 | Host | get a summary of what was agreed, in English and Tamil/Hindi | I can share it with the other side on WhatsApp |
| 9 | Other side | know when the translation is coming | I don’t talk over it |
| 10 | Host | set it up once in under 10 minutes | I actually use it for the next call |

## Solution and user flow

Mozhi sits between the host’s microphone and speakers and the call app, so the call app only ever hears the translated voice.

**One-time setup (about 10 minutes)**

1. Download and install Mozhi on Windows or Mac.
2. Mozhi guides the host to install two free virtual audio cables (VB-Cable on Windows, BlackHole on Mac).
3. Pick your language (English) and a voice for each language.
4. Run a 30-second sound test.

**Before the call**

1. Open Mozhi and choose the pair: English ↔ Tamil or English ↔ Hindi.
2. Optionally add glossary words for this call (vendor name, part names).
3. In the call app’s audio settings, set the microphone to *Mozhi Mic* and the speaker to *Mozhi Speaker*. Mozhi shows a one-screen guide for each app.

**During the call**

1. The host speaks English. Mozhi waits for a short pause (about 0.7 seconds), then translates.
2. The other person hears the sentence in Tamil, about 2–3 seconds after the host stops.
3. The other person replies in Tamil. The host hears it in English through their headphones.
4. Captions in both languages scroll in the Mozhi window. A “translating…” indicator shows while a translation is on its way.
5. When a number, price or date is said, Mozhi shows it highlighted and reads it back: “1,200 units by 15 January — correct?”
6. The host can pause translation at any time (for example, to talk to a colleague in the room).

**After the call**

1. Mozhi shows a summary: decisions, numbers and action items with owners and dates.
2. One click copies the summary in English and in Tamil/Hindi, ready to send on WhatsApp or email.
3. The transcript is saved on the host’s laptop only.

## Functional requirements

P0 is the minimum needed for the demo and the first five test calls; P1 and P2 follow once P0 works end to end.

| ID | Requirement | Details | Priority |
| --- | --- | --- | --- |
| F1 | Capture host’s voice | Read audio from the host’s real microphone | P0 — MVP |
| F2 | Outgoing translation | English speech → text → Tamil/Hindi text → Tamil/Hindi voice, played into the virtual mic | P0 — MVP |
| F3 | Incoming translation | Call audio from the virtual speaker → English text → English voice in the host’s headphones | P0 — MVP |
| F4 | Works with any call app | Meet, Zoom, Teams, WhatsApp Desktop via virtual audio devices; no plug-ins | P0 — MVP |
| F5 | Turn detection | Translate after \~0.7 s of silence; translate sentence by sentence on long turns | P0 — MVP |
| F6 | Language pairs | English ↔ Tamil, English ↔ Hindi; chosen before the call | P0 — MVP |
| F7 | Live captions | Original and translated text for both sides in the Mozhi window | P0 — MVP |
| F8 | Setup guide | Step-by-step install of virtual cables + per-app audio settings + sound test | P0 — MVP |
| F9 | Pause / mute translation | One button to stop sending translated audio | P0 — MVP |
| F10 | Glossary | List of words kept as-is (SKU, MHE, PO, names) | P1 — soon after |
| F11 | Number read-back | Highlight numbers, units and dates; ask the speaker to confirm | P1 — soon after |
| F12 | After-call summary | Decisions, numbers, action items in English + Tamil/Hindi; copy to WhatsApp | P1 — soon after |
| F13 | “Translating…” cue | Short tone or on-screen indicator so the other side waits | P1 — soon after |
| F14 | Voice choice | Pick male/female voice per language from Sarvam’s catalogue | P1 — soon after |
| F15 | Hindi ↔ Tamil | Direct pair without English in the middle | P2 — later |
| F16 | Auto language detection | Detect which language is being spoken | P2 — later |
| F17 | Own-voice option | Translated speech in a cloned version of the speaker’s voice, with consent | P2 — later |
| F18 | English ↔ Mandarin | For the original Chinese-vendor use case (needs a different speech provider) | P2 — later |

## Non-functional requirements

The call must feel like talking through a good interpreter: a short, predictable wait and no wrong numbers.

| Area | Requirement (MVP target) |
| --- | --- |
| Latency | Translated voice starts within 3 s of the speaker stopping, in 90% of turns |
| Speech recognition | Handles Indian-accented English, Hinglish and Tanglish code-mixing |
| Number accuracy | 95%+ of quantities, prices and dates translated correctly (checked on test calls) |
| Understanding | Listener says “I understood” on 80%+ of turns in test calls |
| Voice quality | Natural-sounding preset voice, not robotic; no clipping or echo |
| Echo control | Host must use headphones; app warns if speakers are detected |
| Reliability | If the speech service drops, Mozhi tells the host within 2 s and passes original audio through so the call isn’t silent |
| Privacy | No audio stored by Mozhi; transcripts saved only on the host’s laptop; the other side is told the call is being translated |
| Platforms | Windows 10/11 and macOS (Apple silicon); works with Meet, Zoom, Teams, WhatsApp Desktop |
| Setup | First-time setup under 10 minutes for a non-technical user |
| Security | API keys stored locally and encrypted, never inside shared files |

## Tech stack and architecture

Mozhi is a Python desktop app that routes audio through two virtual cables and uses Sarvam AI for speech-to-text, translation and voice; an LLM is used only after the call.

**How the call app gets the host’s voice:** the call app never hears the real microphone. Mozhi reads the real mic, translates, and plays the translated voice into virtual cable 1. In the call app the microphone is set to cable 1’s output, so the only thing it receives is the translated voice. The call app’s speaker is set to virtual cable 2; Mozhi listens there, translates to English and plays it in the host’s real headphones.

*Diagram: The call app only ever hears the translated voice (Mozhi audio routing · two directions, two virtual cables)*

Both directions run at the same time. Headphones keep the other person’s voice out of the host’s microphone, which prevents an echo loop.

**Components**

| Layer | Choice | Why |
| --- | --- | --- |
| App | Python 3 | Fast to build; good audio and AI libraries |
| Audio in/out | `sounddevice` library | Read the real mic, write to virtual cables and headphones |
| Virtual audio | VB-Cable A + B (Windows), BlackHole 2ch + 16ch (Mac) | Free; acts as the fake mic and fake speaker for any call app |
| Turn detection | Silero VAD | Free, runs on the laptop; detects when someone stops talking |
| Speech-to-text | Sarvam Saaras (streaming WebSocket) | Built for Indian accents, Tamil, Hindi and code-mixing |
| Tamil/Hindi → English | Sarvam speech-to-text-translate mode | Speech straight to English text in one step, saves time |
| English → Tamil/Hindi | Sarvam Translate (Mayura / Sarvam-Translate) | Indian-language translation with glossary support |
| Voice | Sarvam Bulbul v4 Flash | Natural Indian voices, under 250 ms to first audio |
| Glossary | Simple find-and-replace list (JSON file) | Keeps SKU, MHE, PO and names unchanged; no AI needed |
| After-call summary | LLM (Sarvam-105B, or Gemini/Claude) | Turns the transcript into decisions and action items in both languages |
| UI | PySide (Qt) window, or a local web page | Captions, language picker, pause button, summary |
| Packaging | PyInstaller | One installer for Windows and Mac |
| Storage | Local files only (transcripts, settings) | Privacy; nothing on a server |

**Where the LLM is used:** only after the call, for the summary. It is kept out of the live path because it would add delay.

## Competitive landscape

The core mechanism (desktop app + virtual mic + two-way voice) already exists; Mozhi competes on being built for Indian business and operations calls.

| Product | Type | Works across call apps | Other side installs? | Notes |
| --- | --- | --- | --- | --- |
| [Google Meet speech translation](https://workspaceupdates.googleblog.com/2026/10/real-time-speech-translation-in-google-Meet-expands-to-63-languages-with-automatic-language-detection.html) | Built into Meet | No, Meet only | No | 63 languages; needs an eligible Workspace or Google AI plan on the organiser’s side |
| [Microsoft Teams Interpreter](https://learn.microsoft.com/en-us/microsoftteams/interpreter-agent-teams) | Built into Teams | No, Teams only | No | Part of Microsoft 365 Copilot licence |
| [Zoom Voice Translator](https://www.zoom.com/en/blog/voice-translation-zoom/) | Built into Zoom | No, Zoom only | No | Paid add-on on Pro/Business/Enterprise |
| [DeepL Voice](https://www.deepl.com/voice-app) | Desktop app + meeting bot | Teams, Zoom, Meet | Yes, to hear translations | Playback only; doesn’t speak into the meeting for you |
| [VoxisLive](https://voxislive.com/) | Desktop app, virtual mic | Yes | No | Closest in architecture; general-purpose, 79 languages |
| [BeLora Connect](https://www.belora-connect.com/) | Desktop app, virtual mic | Yes | No | Already offers Hindi ↔ Tamil pages; closest in languages |
| [Ztalk.ai](https://www.producthunt.com/products/ztalk-ai) | Desktop app, audio device | Yes | No | 30+ languages, free plan limited |
| [Meeting Interpreter](https://www.meetinginterpreter.com/) | Windows app, virtual mic | Yes | No | Uses Gemini, OpenAI or Qwen |

**Where Mozhi is different**

1. **Indian-first speech stack.** Sarvam models tuned for Indian accents, Tamil, Hindi and code-mixed speech, instead of global models.
2. **Built for operations and vendor calls.** Glossary for SKU/MHE/PO terms, number and date read-back, and a commitments summary in both languages.
3. **Grounded in a real user problem** from supply chain design work, with test calls on real vendor and site conversations.

**To validate:** run the same 5-minute English ↔ Tamil test on BeLora Connect and VoxisLive, and compare delay, number accuracy and how natural the Tamil sounds. Points 1 and 2 are claims until this test is done.

## Success metrics

The North Star is **calls completed without a human translator** where the host rates the call “good enough to act on”.

| Type | Metric | MVP target | How it’s measured |
| --- | --- | --- | --- |
| North Star | Calls completed with Mozhi and no human translator | 5 of 5 test calls | Test call log |
| Quality | Turn delay (speaker stops → translated voice starts) | Under 3 s for 90% of turns | App logs timestamps |
| Quality | Number and date accuracy | 95%+ | Compare transcript to what was said |
| Quality | Listener understood the turn | 80%+ of turns | Post-call form for both sides |
| Quality | Translation error rate the host noticed | Under 1 in 10 turns | Host flags a turn in captions |
| Experience | First-time setup time | Under 10 min | Timed with 3 users |
| Experience | Other side’s comfort (1–5) | 4+ average | Post-call form |
| Usefulness | Summary shared after call | 60%+ of calls | Copy-button clicks |
| Cost | Cost per 5-minute call | Under ₹25 | Sarvam usage dashboard |

**Guardrail:** if number accuracy falls below 95%, number read-back becomes P0 for every turn, not just highlighted ones.

## Cost estimate

A 5-minute test call costs roughly ₹20, so Sarvam’s ₹100 free signup credit covers about 4–5 test calls; the whole MVP should cost under ₹500 in API usage.

| Item | Sarvam price (pay as you go, excl. GST) | Use in a 5-min call | Approx. cost |
| --- | --- | --- | --- |
| Speech-to-text, streaming | ₹0.49 / min | 2 streams × 5 min = 10 min | ₹4.90 |
| Text translation | ₹2 / 1,000 characters | \~2,000 characters | ₹4.00 |
| Text-to-speech (Bulbul v4 Flash) | ₹2 / 1,000 characters | \~4,500 characters, both directions | ₹9.00 |
| After-call summary (LLM) | A few paise per call | 1 summary | \~₹0.10 |
| **Total** |  |  | **\~₹18 + GST ≈ ₹21** |

Prices from [Sarvam’s pricing page](https://docs.sarvam.ai/api/getting-started/pricing). Character counts are estimates based on about 130 spoken words a minute.

**Other costs:** virtual audio cables, Silero VAD, Python and PyInstaller are free. A 30-minute real call would cost about ₹110–130.

**Ways to cut cost:** only stream audio when someone is speaking (VAD gate), keep demo calls short, and use the speech-to-text-translate mode for the incoming side instead of separate transcription + translation.

## Risks and mitigations

The biggest risks are delay making calls awkward and mistranslated numbers; both are designed for from day one.

| Risk | Impact | Mitigation |
| --- | --- | --- |
| 2–3 s delay makes conversation awkward | People talk over each other | Turn-based design, “translating…” cue, sentence-by-sentence translation, tip to speak in short sentences |
| Hindi and Tamil put the verb at the end; English doesn’t | Translation can’t start until the sentence ends | Wait for the full sentence (VAD pause) instead of word-by-word streaming |
| Wrong numbers, units or dates | Wrong orders, rework | Number highlight + read-back; glossary; numbers in the summary for both sides to confirm |
| Echo loop (other side’s voice re-translated) | Garbled call | Headphones required; app warns if speakers are used |
| Virtual cable setup confuses users | Drop-off before first call | Guided setup with screenshots, sound test, per-app instructions |
| Speech service outage or slow network | Silent or broken call | Detect failure in 2 s, pass original audio through, show a warning |
| Other side doesn’t know AI is translating | Trust and consent issue | Auto-spoken intro line at start: “This call is being translated by Mozhi” |
| Code-mixed speech (Tanglish/Hinglish) misheard | Wrong translation | Use Sarvam’s code-mix-aware models; show captions so host can correct |
| Competitors already do the core flow | Weak differentiation | Focus on ops/vendor features and Indian-language quality; run a side-by-side test |
| API costs grow with use | Credits run out | VAD gating, short demo calls, usage cap in settings |

## Release plan

The MVP takes about 6 weeks, built one direction at a time, ending with a demo video and case study.

1. **Research and setup.** Try Sarvam’s voices and models in the playground; test BeLora Connect and VoxisLive; interview 4–5 colleagues who make vendor or site calls; install VB-Cable and prove audio routing with a pre-recorded clip.
2. **Outgoing direction.** Real mic → VAD → speech-to-text → English→Tamil translation → Tamil voice → virtual mic. Test with a friend on Google Meet.
   - Exit check: friend hears understandable Tamil within 3 s.
3. **Incoming direction.** Virtual speaker → Tamil speech-to-English text → English voice in headphones. Add live captions.
   - Exit check: a full 5-minute two-way call works on Meet.
4. **Hindi, other apps and polish.** Add English ↔ Hindi; test on Zoom, Teams and WhatsApp Desktop; add pause button, “translating…” cue and setup guide.
5. **Glossary, numbers and summary.** Glossary list, number read-back, after-call summary in both languages; package with PyInstaller.
6. **Test and present.** 5 real test calls with supervisors/vendors, collect metrics, fix top issues; record the 60–90 s demo video; write the case study and publish code on GitHub.

**Portfolio deliverables:** demo video (split screen of both sides, on Meet and Zoom), case study page, this PRD, and the GitHub repo with an installer.

## Future scope

After the MVP, Mozhi goes back to the original problem: English ↔ Mandarin for calls with Chinese vendors.

- **v2 — Mandarin.** Swap in a speech provider that supports Chinese (Sarvam covers Indian languages only). Tencent Meeting and WeChat calls on the vendor side work the same way through the virtual cables.
- **v2 — Simultaneous mode.** Start translating before the speaker finishes, for languages with similar word order.
- **v2 — Own-voice option.** Translated speech in the speaker’s cloned voice, with clear consent.
- **v3 — Chrome extension.** For people who join Meet or Teams in the browser and can’t install desktop software.
- **v3 — Team features.** Shared glossaries per team or vendor, call history, export to email or a tracker.

## Sources

- [Sarvam AI pricing](https://docs.sarvam.ai/api/getting-started/pricing)
- [Sarvam Speech-to-Text (Saaras)](https://www.sarvam.ai/apis/speech-to-text)
- [Sarvam Bulbul v4 Flash](https://www.sarvam.ai/blogs/bulbul-v4-flash/)
- [Sarvam voices and voice cloning](https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/voices)
- [Google Meet speech translation, 63 languages](https://workspaceupdates.googleblog.com/2026/10/real-time-speech-translation-in-google-Meet-expands-to-63-languages-with-automatic-language-detection.html)
- [Microsoft Teams Interpreter agent](https://learn.microsoft.com/en-us/microsoftteams/interpreter-agent-teams)
- [Zoom Voice Translator](https://www.zoom.com/en/blog/voice-translation-zoom/)
- [DeepL Voice desktop app](https://support.deepl.com/hc/en-us/articles/30127280776988-Get-started-DeepL-Voice-Desktop-App)
- [VoxisLive](https://voxislive.com/)
- [BeLora Connect](https://www.belora-connect.com/)
