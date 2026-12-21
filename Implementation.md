# Mozhi — Implementation Plan

Dec 20, 2026 · Built from [Mozhi_PRD.md](Mozhi_PRD.md) (what) and [Architecture.md](Architecture.md) (how)

This plan breaks the Windows MVP into seven phases, from an empty repo to five real test calls. Every P0 and P1 requirement is built by the end. Each phase lists its tasks, what it produces, how it is tested, and the check that must pass before the next phase starts.

**Working rule:** every phase ends with a **stop point**. Results are reported, and the next phase starts only after a go-ahead.

---

## 1. Timeline at a glance

| Phase | Name | Length | Ends with |
| --- | --- | --- | --- |
| 0 | Project setup | 1 day | Empty app runs; tests run |
| 1 | Routing proof | 2–3 days | Tests A–D pass with real Meet and real headphones |
| 2 | Sarvam client + outgoing direction | 1 week | A friend on Meet hears understandable Tamil within 3 s |
| 3 | Incoming direction + turn-taking | 1 week | A full 5-minute two-way call on Meet |
| 4 | All language pairs, reliability, core UI | 1.5 weeks | Setup under 10 min; failure tests pass; all 6 directions work |
| 5 | P1 features | 1.5 weeks | Glossary, read-back, summary, voices, history, dark mode working; number accuracy ≥ 95% on test clips |
| 6 | Package, field test, demo | 1 week | Installer; 5 of 5 real calls without a translator; demo video |
| | **Total** | **about 7 weeks** | |

The PRD estimates 6 weeks. The extra week comes from moving Hindi ↔ Tamil into the build, the new routing work (process loopback, wired and Bluetooth fallbacks) and building every P1 feature.

---

## 2. What you need to provide

| Item | Needed by | Notes |
| --- | --- | --- |
| Sarvam account and API key | Phase 2 | The ₹100 free credit covers about 4–5 five-minute calls; plan to top up about ₹500 for the whole project |
| VB-CABLE installed | Phase 1 | Free, from VB-Audio's website |
| Bluetooth headphones | Phase 1 | For test C and the main setup |
| USB headphones (if available) | Phase 1 | Second check for test C |
| Wired 3.5 mm headphones | Phase 1 | To check the wired fallback |
| A second device for "the other side" | Phase 1 | Phone or second laptop joining Meet |
| A Tamil speaker and a Hindi speaker to test with | Phases 2–3 (Tamil), 4 (Hindi) | A friend is enough until Phase 6 |
| Zoom and Teams accounts | Phase 4 | Free tiers are fine |
| 5 real supervisors or vendors for field calls | Phase 6 | Arranged during Phase 5 |

---

## 3. Requirement coverage

Every PRD requirement, plus the ones added in Architecture.md, and the phase that delivers it.

| ID | Requirement | Priority | Phase |
| --- | --- | --- | --- |
| F1 | Capture host's voice | P0 | 2 |
| F2 | Outgoing translation | P0 | 2 |
| F3 | Incoming translation | P0 | 3 |
| F4 | Works with any call app | P0 | 1 (routing), 4 (all apps) |
| F5 | Turn detection | P0 | 2 (outgoing), 3 (incoming + gating) |
| F6 | Language pairs (any of en, ta, hi on either side) | P0 | 2 (en→ta), 4 (all 6 directions) |
| F7 | Live captions | P0 | 3 (debug), 4 (live-call screen) |
| F8 | Setup guide | P0 | 4 |
| F9 | Pause / mute translation | P0 | 4 |
| F10 | Glossary | P1 | 5 |
| F11 | Number read-back | P1 | 5 |
| F12 | After-call summary | P1 | 5 |
| F13 | "Translating…" cue | P1 | 4 |
| F14 | Voice choice | P1 | 5 |
| F15 | Hindi ↔ Tamil (moved up from P2) | P1 | 4 |
| F19 | API key entry (encrypted) | P0 | 4 |
| F20 | Pre-call routing check | P0 | 4 |
| F21 | Service failure fallback (pass-through) | P0 | 4 |
| F22 | Consent intro line | P1 | 5 |
| F23 | Call history | P1 | 5 |
| F24 | Dark mode | P1 | 5 |
| F16–F18 | Auto language detection, own voice, Mandarin | P2 | Not in this plan (v2) |

---

## Phase 0 — Project setup (1 day)

**Goal:** a clean, runnable project skeleton that matches the layout in Architecture.md §10.2.

**Tasks**

1. Create the git repo and `.gitignore` (venv, logs, `%APPDATA%` test data, secrets).
2. Decide what happens to the earlier spike code (`mozhi/audio/process_loopback.py`, `mozhi/audio/endpoints.py`, `tools/routing_tests.py`): keep and move into the new layout, or delete.
3. Python 3.12 virtual environment; `requirements.txt` pinned:
   - `numpy`, `scipy` (or `soxr`), `sounddevice`, `comtypes`, `pycaw`, `psutil`, `onnxruntime`, `pywebview`, `websockets`, `httpx`
   - Dev: `pytest`, `ruff`
4. Create the folder layout: `mozhi/{audio,engine,sarvam,features,storage,ui}`, `tools/`, `tests/`.
5. `config.py`: paths under `%APPDATA%\Mozhi\`, load and save `settings.json` with defaults.
6. Logging: a rotating `mozhi.log`, with a filter that never prints the API key.
7. `app.py` that opens an empty pywebview window, to prove the UI stack works.
8. `README.md` with how to set up and run.

**Done when**

- `python -m mozhi` opens an empty Mozhi window.
- `pytest` runs (0 tests) and `ruff` passes.
- First commit made.

**Stop point:** report, and wait for the go-ahead.

---

## Phase 1 — Routing proof (2–3 days)

**Goal:** prove on this laptop, with real call apps and real headphones, that the audio routing in Architecture.md §3 works before any translation is built.

**Prerequisites:** VB-CABLE installed; Bluetooth headphones (USB and wired if available); a second device on Meet.

**Tasks**

1. `audio/devices.py`:
   - List input and output endpoints with their endpoint IDs.
   - Mute and unmute at the device; read and set volume.
   - Detect when two devices are the same endpoint.
   - Detect a Bluetooth hands-free mic (`BTHHFENUM` enumerator, "Hands-Free" name as a backup).
   - Find `CABLE Input` and `CABLE Output`.
2. `audio/process_loopback.py`: exclude-mode capture of everything except Mozhi's process tree, delivered into a ring buffer.
3. `audio/sessions.py`:
   - List audio sessions with their peak level.
   - Set an app's session volume (for the wired fallback).
4. `audio/playback.py`: play a buffer to a named device (`CABLE Input`, headphones).
5. `audio/mic.py`: open the real mic by name.
6. Upgrade `tools/routing_tests.py` to run against a **real call**:
   - **A.** Meet speaker = laptop speakers, speakers muted. The loopback level is logged in dBFS while the other device talks or plays audio.
   - **B.** Volume 0 instead of mute (only needed if A fails on this driver).
   - **C.** An English line plays in the headphones while the speakers stay muted. A person confirms they heard it in the headphones and nothing came from the speakers. Run for Bluetooth, USB and wired.
   - **D.** Mozhi plays into the headphones and into `CABLE Input` while capturing. Mozhi's audio must never appear in the capture.
   - **Wired fallback.** Detect the same endpoint, turn the call app down to 15%, apply +16.5 dB, and confirm the level is restored.
   - **Outgoing path.** Mozhi plays a recorded clip into `CABLE Input`, with Meet's mic set to `CABLE Output`. The other device hears it clearly.
7. **WhatsApp Desktop check** (moved up from Phase 4 so any surprise is found early). *Done; WhatsApp is now set aside (Architecture.md §3.6):*
   - Does it have its own mic and speaker settings?
   - If not, set the Windows default and default-communications devices (mic = `CABLE Output`, speaker = laptop speakers, muted). Confirm both directions work with Mozhi's devices opened by name.
8. "Listening to" check: start Spotify or YouTube during a test and confirm the session scan names it.

**Tests**

- Unit tests for the same-endpoint and Bluetooth hands-free detection, using faked device lists.
- The routing test script, saving a JSON log per run to `logs/`.

**Done when**

- A, C and D pass with real Meet audio.
- C passes on Bluetooth headphones, plus USB if available.
- The wired fallback restores the level within ±1 dB.
- The other device hears a clip played into `CABLE Input` clearly.
- ~~WhatsApp's setup path is known and works.~~ Set aside: its incoming audio cannot be captured with process loopback (Architecture.md §3.6).

**Stop point:** report the results with dBFS levels, and wait for the go-ahead.

**If something fails**

- **A fails:** use volume 0 (test B) and update the setup guide.
- **WhatsApp can't be routed:** mark it "not supported in MVP" in the setup guide, and raise it as a decision.

---

## Phase 2 — Sarvam client and outgoing direction (1 week)

**Goal:** the host speaks English, and the other person on Meet hears Tamil within 3 seconds.

**Prerequisites:** the Sarvam API key; a Tamil-speaking friend on Meet.

**Tasks**

1. **Confirm Sarvam's API** against the current docs: endpoints, auth header, language codes, the streaming STT protocol, whether STT-translate returns the original text, TTS output format and sample rate, and the voice IDs. Write the findings into Architecture.md §4.2.
2. `sarvam/client.py`, async, keeping its connections warm:
   - `stt_stream(lang)`: WebSocket; send frames, flush, get the final text
   - `stt_translate_stream(src)`: the same, returning English
   - `translate(text, src, tgt)`
   - `tts_stream(text, lang, voice)`: yields audio chunks
   - Timeouts, retries, and counting characters and seconds for cost tracking
3. `secrets.py`: store and load the API key with Windows DPAPI. A developer can override it with an environment variable.
4. `engine/vad.py`: Silero VAD as an ONNX model. Implement the segmenter rules: start after 3 frames ≥ 0.5, 300 ms pre-roll, end after 0.7 s of silence, split after 8 s at the next 300 ms pause.
5. `audio/resample.py`: 48 kHz to 16 kHz mono, and TTS output rate to the device rate.
6. `engine/routing.py`: the language table from Architecture.md §4.1, implemented for **all** pairs now (cheap to write), but only English → Tamil is tested in this phase.
7. `engine/pipeline.py`: one direction, `mic → VAD → STT (en) → Translate en→ta → TTS ta → CABLE Input`, with streaming playback.
8. Per-turn timing log: speech end, STT final, translate done, TTS first byte, playback start.
9. A small debug window (or terminal output) showing each turn's text and timings.

**Tests**

- Unit tests for the routing table (all 6 directions), the VAD segmenter on recorded clips, and the resampler.
- Offline pipeline test: a recorded English clip through the whole pipeline, saving the translated audio to a temporary file for listening. Delete it afterwards; the app itself never stores audio.
- Live test on Meet with the Tamil-speaking friend: 10+ turns.

**Done when**

- The friend hears understandable Tamil.
- Voice starts within 3 s of the host stopping in at least 9 of 10 turns (from the timing log).
- No audio glitches or clipping.

**Stop point:** report the latency figures and the friend's feedback, and wait for the go-ahead.

**Budget:** about ₹20–40 of Sarvam credit.

**Progress (20 Dec 2026):** tasks 1–9 built; `tools/run_pipeline.py` is the terminal view (task 9). The client has one `stt_session(lang, mode)` for both `stt_stream` and `stt_translate_stream` (mode `transcribe` or `translate`). Offline test, 6 turns of Windows' English voice: voice started a median 1.75 s after speech ended (90th percentile 2.34 s), 6/6 within 3 s, about ₹1.2. **Still to do:** the live Meet test with a Tamil speaker.

---

## Phase 3 — Incoming direction and turn-taking (1 week)

**Goal:** a full two-way English ↔ Tamil call on Meet, where the host hears only English and nothing echoes.

**Tasks**

1. Second pipeline instance: `loopback → downmix/resample → VAD → STT-translate (ta→en) → TTS en → headphones`.
2. If STT-translate does not return the Tamil text, add the parallel caption-only STT call (Architecture.md §4.1).
3. `engine/gating.py`:
   - **Echo gate:** drop incoming frames while outgoing audio is playing into `CABLE Input`, plus 1 s after.
   - **English queue:** incoming segments queue while English plays; they are never dropped.
   - **Queue cap:** about 30 s of speech. Show "Catching up…" while it is backed up; above the cap, mark the oldest segment "[missed speech]".
4. `engine/session.py`: a call object that owns both pipelines, start and stop, the transcript and the metrics.
5. Wired fallback wired into the session: when the same endpoint is detected, turn the call app down and add gain; restore both when the call ends.
6. Captions in the debug window, both directions: speaker, time, original text, translation.
7. Transcript writer: appends each turn to `calls/<date_time>/transcript.md` as the call goes.

**Tests**

- Unit tests for the gating rules: gate timing, queue order, cap behaviour.
- Echo test: the friend puts their phone on speaker. Mozhi must not translate its own Tamil coming back.
- Talk-over test: the friend keeps talking while English plays. Nothing is lost; it is all played in order.
- A 5-minute two-way call on Meet.

**Done when**

- A 5-minute English ↔ Tamil call works both ways.
- The host hears only English.
- There is no echo loop with a speakerphone on the far side.
- The transcript file is complete.

**Stop point:** report, and wait for the go-ahead.

**Budget:** about ₹40–60.

**Live calls (20 Dec 2026),** English ↔ Tamil on Meet, the friend on a phone:
- **21:54 (2 min):** worked both ways. The friend: "கேட்குது, தமிழ்ல நல்லா கேட்குது" (it's audible, well in Tamil). Outgoing 12/14 turns within 3 s (median 2.0 s); incoming 9/9 (median 1.2 s). Both misses were waits behind the host's previous longer turn.
- **22:07 (2.5 min), friend on speakerphone:** no echo got through (0 echo turns). But while the host talked continuously, the gate silenced the incoming side for 80 s, and the friend's words were lost until the host paused. Led to the echo-aware gate (Phase 4, item 9a). With pauses, incoming 7/9 within 3 s and turns queued in order.
- **Setup findings:** Meet's mic and speaker were swapped in the first call, and Meet's own mute was on in another. Both are now in the Phase 4 pre-call check (Architecture.md §8) and setup guide. Without Mozhi running, neither side hears the other.

**Progress (20 Dec 2026):** tasks 1–7 built. `tools/run_call.py` is the debug view (captions for both sides). Offline Tamil → English: voice in 1.2–1.8 s, numbers right, caption STT gives the full Tamil sentence. The echo text check's threshold was set from real round trips (Architecture.md §5.2). Device smoke test: all streams open and close cleanly, the same-endpoint (wired) case is detected, and a turn in flight at End still reaches the transcript. **Still to do:** the live Meet tests with a Tamil speaker (echo, talk-over, 5-minute call), plus the Phase 2 leftovers (10 paused English turns, listener feedback).

---

## Phase 4 — All language pairs, reliability and core UI (1.5 weeks)

**Goal:** everything P0 works through the real Mozhi UI, for all six language directions and all four call apps. A non-technical user can set it up in under 10 minutes.

### 4a. Language pairs and apps

1. Turn on all six directions (en↔ta, en↔hi, ta↔hi) from the routing table.
2. Test each direction with a speaker of that language: at least 5 turns each.
3. Test on Zoom and Teams. For each, compare the app's session meter with Mozhi's capture, as in the WhatsApp check; if the capture is silent, switch to endpoint loopback of the laptop speakers (Architecture.md §3.6).

### 4b. Reliability (F20, F21)

4. **Failure detection:** no STT final within 2 s of the flush, HTTP/WebSocket errors, or a missed heartbeat. Status goes to **Offline**.
5. **Pass-through:** the real mic goes straight to `CABLE Input` and the captured audio straight to the headphones. Background retry with backoff; switch back automatically when the service returns.
6. **Device monitor** (`IMMNotificationClient` plus endpoint volume callbacks):
   - Headphones unplugged → pause and show a banner. Never fall back to the laptop speakers.
   - Laptop speakers unmuted → banner with one-click re-mute.
7. **Pre-call check** (Architecture.md §8): every pass, warn and block rule.
8. **"Listening to" scan** every second during calls.
9. **Pause** (F9): stops listening to the host's mic (no STT, no cost), drops any translation still queued, and sends nothing into the call. Resuming never plays anything said while paused. (Phase 2 live test: the call app's own mute doesn't stop Mozhi, see Edge-cases APP-04.)
9a. **Echo-aware gate** (replaces the always-on gate; found in the Phase 3 calls, Architecture.md §5.2). Today the incoming capture is silenced whenever the outgoing voice plays, plus 1 s, so the other person's words are lost if they talk over the translation (80 s gated in a 2.5-minute call). New logic:
   - **Default: no gate.** Incoming speech is always processed, relying on the call app's echo cancellation on the far side.
   - **Echo detection:** while each outgoing turn plays, compare the loudness envelope of the incoming capture with the envelope of what Mozhi sent, at 0.2–1.5 s delays. If they move together, there is echo.
   - **Echo found:** switch the gate on for the outgoing playback plus 1 s (the current behaviour), and show "Echo from their side: ask them to lower the speaker volume or use earphones". Switch it off again after a few clean turns.
   - **Overlapping turns:** an incoming turn that overlaps outgoing playback gets a stricter echo text check (0.6 instead of 0.8). Turns after playback keep 0.8, so real replies that repeat the host are kept.
   - **Nothing silent:** turns dropped as echo still show in captions and the transcript as "(not played: echo)", and are counted in the metrics.
   - **Tests:** unit tests on synthetic echo (delayed, filtered copies of the outgoing audio) and no-echo speech. A live call with the far side on speakerphone, talking over the translation, to tune the detection threshold.

### 4c. Core UI (pywebview, local HTML/CSS/JS)

10. Design tokens from the design system: ink and parchment, light and dark variables, spacing, radii. Fonts (Anek Latin, Anek Tamil, Anek Devanagari, Inter, JetBrains Mono) and icons bundled locally.
11. `ui/bridge.py`:
    - JS → Python calls: start, pause, end, save settings, run check, test sound.
    - Python → JS events: `caption`, `status`, `warning`, `listening_to`, `readback`.
12. **Setup guide** (F8, F19), steps 1–9 from Architecture.md §9: API key, VB-CABLE link-out with automatic detection, headphones, mic advice, a screen per call app, one-click mute, Do not disturb, voices (defaults), 30-second sound test.
13. **Before the call** screen: "You speak" and "They speak" pickers (any of the three, must differ), per-call glossary field (stored now, used in Phase 5), pre-call check results, Start translating.
14. **Live call** compact window (380 × 640, always on top): status pill, timer, captions, "Listening to…", "Catching up…", offline banner, Pause, End. The main window hides during the call.
15. **Settings (basic):** devices (mic, headphones, laptop speakers), API key, privacy note.
16. **"Translating…" cue** (F13): the on-screen pill, plus a soft 150 ms tone into `CABLE Input` that can be turned off.
17. All warning texts, including the exact wired-headphone message:
    > "With wired headphones you'll hear the other person faintly under the translation. Use Bluetooth or USB headphones to hear only the translation."

### Tests

- Failure tests: pull the network mid-call, unplug the headphones, unmute the speakers, start Spotify mid-call.
- Setup timing: one person who hasn't seen Mozhi, timed from install to a finished sound test.
- Call-app matrix: Meet (Chrome and Edge), Zoom, Teams × Bluetooth and wired headphones.

**Done when**

- All six directions translate correctly in live tests.
- Meet, Zoom and Teams all work.
- Mozhi reports Offline within 2 s, and the call never goes silent.
- First-time setup takes under 10 minutes.

**Progress (20 Dec 2026):** items 1 and 4–17 built; 140 unit tests pass.
- **Engine:** Pause (outgoing only; drops queued turns and the voice in progress), pass-through and Offline (stall, network error or missed heartbeat; recovery with backoff), the echo-aware gate (synthetic echo scores 0.89–0.93, unrelated speech at most 0.33; threshold 0.55), the 1 s device monitor (headphones, speakers, "Listening to", the call app's own mic and speaker), and the "Translating…" tone. Details in Architecture.md §5.2, §7, §8.
- **UI:** the setup guide (9 steps), Before the call (language pair, glossary field, pre-call check, Start translating), Settings (devices, voices with preview, tone and dark-mode toggles, API key, privacy), and the live window. Fonts bundled; checked in light and dark against the mockups.
- **Checked on this laptop:** the real pre-call check (VB-CABLE, mic, key, Windows version all pass; headphones correctly block when the AirPods are off), and a full call cycle through the UI with real devices: live window opens and the main window hides, Pause/Resume switch the modes, End restores everything and the main window shows the transcript banner.
- **Still to do (live, with the host):** first-run setup timing, Meet call with Pause, a speakerphone talk-over call to tune the echo gate, the failure tests (network pull, headphones unplugged, speakers unmuted, Spotify), all six directions (Hindi speaker), Zoom and Teams, and the Phase 3 carry-overs (5-minute call, 9/10 within 3 s).

**Live call 1 (21 Dec 2026, Meet, AirPods, en↔ta, 13 min, ₹11.9):**
- Latency: outgoing 37/39 voiced turns within 3 s (median 1.8 s, p90 2.1 s); incoming 26/27 (median 1.1 s, p90 1.3 s). Covers the Phase 3 carry-overs (5-minute call, 9/10 within 3 s).
- The host heard the Tamil original under the English: Meet's speaker was on "Default", which followed Windows' default output (the AirPods), not the laptop speakers. Same cause for "unmuting the speakers changed nothing". New warning added: call app playing into Mozhi's headphones (Architecture.md §8).
- Pause: the friend heard nothing, the host kept hearing the friend translated (as designed, F9).
- Headphones in the case: both sides paused at once, resumed when they came back (new stream opened fine). Speakers unmuted: warning shown within 1 s.
- Wi-Fi off: Mozhi went Offline at once (network error) and came back 32 s after Wi-Fi returned, but Wi-Fi off also cuts the Meet call itself, so pass-through can't be heard. The real offline test needs Sarvam blocked while Meet stays connected.
- Echo scores with no speakerphone: at most 0.49 (threshold 0.55); the gate never switched on, nothing gated, no turns dropped as echo.

**Stop point:** report the matrix and setup time, and wait for the go-ahead.

**Budget:** about ₹80–120.

---

## Phase 5 — P1 features (1.5 weeks)

**Goal:** the features that make Mozhi useful for operations calls: glossary, numbers, summary, voices, consent, history, dark mode.

**Tasks**

1. **Glossary** (F10), `features/glossary.py`:
   - Saved list plus per-call words.
   - Placeholder tokens before translation, restored after. Case-insensitive, whole words, longest first.
   - Optional "say it as" spelling for TTS.
   - Chips in Before the call and in Settings ("+ Add word", remove).
   - If Sarvam Translate's own glossary support proves reliable, switch to it behind the same interface.
2. **Number read-back** (F11), `features/numbers.py`:
   - Find and normalise digits, Indian grouping, lakh and crore, number words in en/ta/hi, ₹ and currency words, units, dates, times and relative dates.
   - Cross-check source against translation, and flag mismatches.
   - **Numbers from the other side:** a read-back card. *Correct* confirms. *Repeat* speaks a request in their language.
   - **Numbers from the host:** a spoken confirmation question to the other side in their language.
   - Setting: read back on every turn with a number (the PRD guardrail).
   - Number chips in captions, in JetBrains Mono.
3. **After-call summary** (F12), `features/summary.py`:
   - A `SummaryProvider` interface with the Sarvam LLM implementation.
   - Prompt returning the JSON in Architecture.md §6.6, with JSON validation and one retry.
   - Summary numbers cross-checked against the read-back module; disagreements flagged.
   - **After the call** screen: decisions, numbers and action items as cards; English / other-language toggle; **Copy for WhatsApp** (both languages, `*bold*` headings); **Save transcript** (export a copy).
4. **Voice choice** (F14): per-language voice list with a preview in Settings and setup.
5. **Consent intro line** (F22): pre-generated per language and voice, cached, played at call start.
6. **Call history** (F23): a list of past calls (date, length, language pair). Open one to see its transcript and summary.
7. **Dark mode** (F24): the dark token set, with a toggle in Settings.
8. **"Flag this turn"** on each caption, to count errors the host noticed.
9. **Cost tracking:** per-call cost estimate in `metrics.json`, plus an optional per-call and per-month cap (warn near the cap; pass-through at the cap).

**Tests**

- Number test set: 100+ sentences in en/ta/hi with quantities, prices and dates. Extraction and normalisation accuracy measured, and the cross-check run against real translations.
- Glossary round trip: terms survive translation unchanged, in every direction.
- Summary on 3 recorded test transcripts: decisions and action items checked by hand; numbers must match.
- Copy for WhatsApp pasted into WhatsApp to check the formatting.

**Done when**

- Number accuracy is at least 95% on the test set.
- Glossary terms survive in all six directions.
- The summary is correct on the 3 test transcripts.
- All P1 screens work in light and dark mode.

**Progress (21 Dec 2026):** all 9 tasks built; 217 unit tests pass. Details are in Architecture.md §6 and §11–12.

| Done-when check | Result |
| --- | --- |
| Number accuracy ≥ 95% | **100%** extraction: 171/171 values in 114 sentences (42 en, 36 ta, 36 hi). Live cross-check against real Sarvam translations: 228/228 with numbers sent as digits. Sending raw text gave 212/228, with 10 real number changes by Sarvam. |
| Glossary survives 6 directions | **Yes**, live, with into-English through real speech. 17/18 over 3 rounds. The one miss (hi→ta lost "SKU 4471") was flagged on screen. |
| Summary correct on 3 transcripts | **Yes**: 12/12 runs (3 transcripts × 4) with every number, owner, due date and language right. `tools/summary_accuracy.py` reruns it. |
| Copy for WhatsApp | Text checked: `*bold*` headings, both languages, ✓/⚠ marks. **Pasting it into WhatsApp is left to the host.** |
| P1 screens in light and dark | History, After the call (summary, working, failed and none), Settings, and the live window with read-back card, intro bar and cost cap, all checked as screenshots in both themes. |

- **Changed from the plan, by test result:**
  - Spoken number words are sent as digits, which fixes most of Sarvam's number errors.
  - From Tamil or Hindi, the glossary translates plainly first, because placeholders garbled ta→hi.
  - The consent line plays when the other person first speaks, not at start.
  - Female voices for Tamil come from other languages, since Sarvam has none for Tamil.
  - Summary dates, confirmations and languages are checked in code.
- **Fixed along the way:**
  - Read-back cards, flags and announcements would have crashed. A `side`/`kind` key in the event data collided with the emit function's own parameter.
  - "Yes" in Tamil and Hindi wasn't recognised, because of the vowel-sign word boundary.
- **Spent:** about ₹40 on Sarvam (number checks about ₹30, glossary and summary checks about ₹8).
- **Still to do (live, with the host):**
  - Read-back and the consent line on a real Meet call.
  - Pasting a summary into WhatsApp.
  - The Phase 4 live tests deferred earlier: speakerphone echo, Hindi speaker, Zoom/Teams, the offline test, setup timing.

**Stop point:** report, and wait for the go-ahead.

**Budget:** about ₹60–100.

---

## Phase 6 — Package, field test, demo (1 week)

**Goal:** an installable Mozhi, proven on 5 real calls, with portfolio material.

**Tasks**

1. ~~**PyInstaller** one-folder build, then an **Inno Setup** installer.~~ **Script installer** (changed: Smart App Control blocks unsigned executables; Architecture.md §13). Bundle Python, onnxruntime, the Silero ONNX model, the front-end files and fonts. Check for WebView2 and install it if missing. Do not bundle VB-CABLE.
2. **Clean-machine test:** install on a second Windows laptop (or a fresh user account) and run setup from scratch.
3. **Five field calls** with real supervisors or vendors (Tamil and Hindi). Collect:
   - Turn delay, number accuracy and flagged turns (from `metrics.json`)
   - Post-call form for both sides (understood %, comfort 1–5)
   - Whether the summary was copied and shared
   - Cost per call
4. Fix the top issues found in field calls.
5. **Demo video**, 60–90 s: split screen of both sides, on Meet and Zoom.
6. **Update the PRD** with all decisions from Architecture.md, and write the case study. Publish the code on GitHub with the installer as a release.

**Done when**, against the PRD success metrics:

| Metric | Target |
| --- | --- |
| Calls completed without a human translator | 5 of 5 |
| Turn delay under 3 s | 90% of turns |
| Number and date accuracy | 95%+ |
| Listener understood | 80%+ of turns |
| Host-noticed errors | Under 1 in 10 turns |
| Setup time | Under 10 min |
| Other side's comfort | 4+ average |
| Summary shared | 60%+ of calls |
| Cost per 5-minute call | Under ₹25 |

**Progress (21 Dec 2026):**
- **Task 1 done.** `packaging/install.ps1` + `uninstall.ps1`, built by `tools/build_release.py`. Installed and tested on this laptop with Smart App Control on (Architecture.md §13): 34 s fresh install, no blocks, upgrade and uninstall work, a tampered download is refused.
- **Field-call tools ready.** [Field-test-kit.md](Field-test-kit.md) (checklists, post-call forms in Tamil, Hindi and English) and `tools/field_report.py`, which scores calls against the table above. Run on the 6 Phase 4–5 test calls: delay 84% within 3 s (✗), cost ₹11.3 per 5 min (✓), no flagged turns (✓), no summaries shared (✗); the rest needs forms.
- 226 unit tests pass.
- **Still to do (with the user):** the clean-machine test, the five field calls, fixes, the demo video, the PRD update and case study, and publishing the GitHub release.

**Stop point:** final report with the metrics.

**Budget:** about ₹150–200 for five calls plus retests.

---

## 4. Budget summary (Sarvam usage)

| Phase | Estimate |
| --- | --- |
| 2 | ₹20–40 |
| 3 | ₹40–60 |
| 4 | ₹80–120 |
| 5 | ₹60–100 |
| 6 | ₹150–200 |
| **Total** | **about ₹350–520** |

This is in line with the PRD's estimate of under ₹500 for the MVP. The ₹100 free credit covers Phases 2 and most of 3.

---

## 5. Risks by phase

| Phase | Risk | Plan |
| --- | --- | --- |
| 1 | Endpoint mute behaves differently on another driver | Volume 0 fallback (test B) |
| 1 | WhatsApp can't be routed | Happened: incoming audio bypasses process loopback. Decided Dec 20, 2026: set aside; Meet first, then Zoom and Teams |
| 4 | Zoom or Teams bypass process loopback like WhatsApp | Endpoint loopback of the laptop speakers (proven with WhatsApp in Phase 1) |
| 2 | Sarvam's API differs from what Architecture.md assumes | All Sarvam calls sit in one module; adjust there and update the docs |
| 2 | Latency over 3 s | Tune the VAD end-of-turn (0.6–0.8 s), keep connections warm, check where the time goes in the timing log |
| 3 | Far-end echo still gets through the gate | Lengthen the tail; add a text-similarity check (drop incoming text that matches the last outgoing translation) |
| 4 | Setup takes longer than 10 min | Cut steps using automatic detection; record a short video guide |
| 5 | Number accuracy under 95% | Make read-back run on every turn with a number (the PRD guardrail); add glossary entries for units |
| 6 | Field partners unavailable | Line up 7–8 candidates during Phase 5 |

---

## 6. Definition of done (every phase)

- Code is in git, with clear commits.
- Unit tests for the new logic pass; `ruff` is clean.
- The phase's exit check is met and shown with logs or numbers.
- No audio is written to disk by the app, and the API key never appears in logs.
- Architecture.md is updated if anything changed during the phase.
- Results are reported, and the next phase waits for a go-ahead.
