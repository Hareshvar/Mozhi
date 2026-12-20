# Mozhi — Edge Cases

Dec 20, 2026 · Built from [Mozhi_PRD.md](Mozhi_PRD.md), [Architecture.md](Architecture.md) and [Implementation.md](Implementation.md)

This document lists what can go wrong or behave unexpectedly in Mozhi, and what Mozhi should do in each case. It is used as a checklist while building and testing each phase.

**How to read the tables**

- **Expected behaviour** is what Mozhi must do.
- **Where** points to the section of Architecture.md (§) or the Implementation phase (P) that handles it.
- **NEW** means the case isn't covered by the existing docs. The behaviour shown is a recommended default; each one is listed again in [§14 Decisions needed](#14-decisions-needed).

---

## 1. Setup and environment

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| SET-01 | VB-CABLE not installed | Pre-call check blocks start; setup step links to VB-Audio | §8, P4 |
| SET-02 | VB-CABLE installed but not showing until restart | Setup says "Restart Windows, then reopen Mozhi" if the device isn't found 30 s after the installer closes | NEW |
| SET-03 | Corporate laptop: no admin rights to install VB-CABLE | Setup explains that IT must install it, with a one-page note to send them. Mozhi can't work without it | NEW |
| SET-04 | Other virtual audio software already installed (VB-Cable A+B, Voicemeeter) | Look for `CABLE Input`/`CABLE Output` by exact name only; ignore the others; never use A+B | §3.1 |
| SET-05 | Windows older than 10 version 2004 | Setup blocks with a clear message; process loopback isn't available | §7, §8 |
| SET-06 | WebView2 runtime missing (some Windows 10 machines) | The installer installs it; if that fails, Mozhi shows a plain error with a download link | §13 |
| SET-07 | Windows microphone privacy switch is off | The mic opens but delivers silence. Setup and the pre-call check detect "no signal for 5 s while the host is asked to speak" and point to Settings > Privacy > Microphone | NEW |
| SET-08 | No built-in speakers (desktop PC) | Setup asks the host to pick any device to act as the muted "call speaker", for example monitor HDMI audio. If there is none, use the wired fallback (§3.4) | NEW |
| SET-09 | VB-CABLE set to a different sample rate (e.g. 44.1 kHz) | Mozhi resamples to whatever rate the device reports; no user action needed | §3.7 |
| SET-10 | Invalid or mistyped API key | Setup's key check fails with "This key didn't work. Check it in your Sarvam dashboard." | §9, P4 |
| SET-11 | No internet during setup | Steps that don't need the network (devices, mute) still work; key check and voice preview show "Needs internet" | NEW |
| SET-12 | A second copy of Mozhi is opened | Only one instance runs; the second launch brings the first window to the front | NEW |
| SET-13 | Audio enhancements or spatial sound on the headphones | No effect on routing; note in troubleshooting if the English sounds odd | — |

## 2. Devices before and during a call

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| DEV-01 | Headphones and laptop speakers are the same endpoint (wired 3.5 mm) | Warning text as agreed; turn the call app down to 15% and boost the captured audio by +16.5 dB | §3.4 |
| DEV-02 | Headphones disconnected mid-call | Pause translation and show a reconnect banner; never fall back to the laptop speakers | §7 |
| DEV-03 | Bluetooth headphones reconnect with a new endpoint ID | Match by device name as a backup and resume automatically when they return | NEW |
| DEV-04 | Bluetooth headphones' battery dies | Same as DEV-02 | §7 |
| DEV-05 | Host picks the Bluetooth headset mic | Warn with a one-click switch to the built-in mic | §3.5 |
| DEV-06 | The call app switches to the headset mic on its own (Teams/Zoom do this when a headset connects) | The other side would hear the host's raw voice. Mozhi can't see the call app's settings, so the setup guide tells the host to turn off "auto-switch devices" in Teams/Zoom. The pre-call check reminds them if headphones were plugged in after the call app started | NEW |
| DEV-07 | Laptop speakers unmuted mid-call | Banner with one-click re-mute | §7 |
| DEV-08 | Windows changes the default output when headphones connect | No effect: Mozhi opens every device by name, and the call app's speaker setting is set explicitly | §3.1 |
| DEV-09 | Laptop lid closed, or sleep or hibernate mid-call | On wake, end the call session and save the transcript; show "Call ended because the laptop slept" | NEW |
| DEV-10 | Windows audio service restarts (updates, driver crash) | Loopback and streams fail. Re-open all devices and re-activate loopback, up to 3 times; then go to pass-through and show a banner | NEW |
| DEV-11 | A USB headset is unplugged and plugged into another port | Treated as a reconnect (DEV-03) | NEW |
| DEV-12 | The host changes the headphone volume | No effect on capture or translation | — |
| DEV-13 | The host sets a call app's speaker to "Same as system" and the system default is the headphones | The host hears the untranslated audio. The sound test catches this ("Did you hear the other person in their own language?"); the setup guide says "choose the laptop speakers by name" | NEW |

## 3. Call app behaviour

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| APP-01 | WhatsApp Desktop has no device settings | Use the Windows default devices setup | §3.6, P1 |
| APP-02 | The call app's noise suppression cuts the synthetic voice or the cue tone (Zoom "Background noise suppression", Teams "Noise suppression") | Test in P4. If it happens, the setup guide tells the host to set suppression to Low/Off, or turn on Zoom's "Original sound" | NEW |
| APP-03 | The call app's auto-gain changes the level of CABLE Output | Mozhi plays at a fixed level (about −16 LUFS); setup recommends turning off "Automatically adjust microphone volume" if levels pump | NEW |
| APP-04 | The host mutes themself in the call app | Translations aren't sent, and Mozhi can't tell. The live screen says "Use Mozhi's Pause, not the call app's mute" in the setup tips. **Seen in the Phase 2 live test (20 Dec 2026):** with Meet muted, Mozhi kept hearing the real mic, translating and charging. Translations still queued when the host unmutes would play into the call, so Pause must also stop listening and drop the queue (see F9 in Implementation.md Phase 4) | NEW |
| APP-05 | Join and leave chimes, ringtones, hold music from the call app | VAD may trigger. Empty or very short STT results are dropped (see CON-01); music is filtered by a minimum speech-probability average | NEW |
| APP-06 | Meet in a browser tab while another tab plays audio | Captured as part of Chrome; can't be separated. Setup asks the host to close other tabs that play sound | §3.3 |
| APP-07 | New Teams (`ms-teams.exe`) vs classic Teams (`Teams.exe`) | Both are in the known call-app list for the "Listening to" filter | §3.3 |
| APP-08 | The call app is restarted mid-call | Process loopback in exclude mode keeps working (it doesn't target the call app); nothing to do | §3.2 |
| APP-09 | The call app is not running when Start is pressed | Allowed; Mozhi starts listening and waits for the call | — |

## 4. Audio capture (incoming)

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| CAP-01 | Another app plays sound (Spotify, YouTube, Outlook) | It is captured; "Listening to: …" appears | §3.3 |
| CAP-02 | Windows notification sounds | The host is asked to turn on Do not disturb; short sounds are dropped as empty STT (CON-01) | §3.3 |
| CAP-03 | The other side is in a loud place (factory, construction site) | VAD may stay triggered. The 8 s sentence split keeps segments bounded; STT handles some noise. If a segment is over 20 s without a pause, cut it hard and flag "Noisy line" on the live screen | NEW |
| CAP-04 | The other side's audio is very quiet | Normalise loudness before STT (target about −20 dBFS); show "They sound very quiet" if the level stays below −45 dBFS while VAD hears speech | NEW |
| CAP-05 | The other side's network is choppy (dropouts, robotic audio) | STT quality drops; captions still show what was recognised. No special handling | — |
| CAP-06 | Several people speak on the other side | All are treated as "Them"; the MVP has no speaker separation | — |
| CAP-07 | The other side's phone is on speaker and Mozhi's voice comes back | Echo gate: incoming is dropped while outgoing plays, plus a 1 s tail. If echo still gets through, add a text-similarity check | §5.2, P3 |
| CAP-08 | Mozhi's own audio in the capture | Can't happen: exclude mode skips Mozhi's process tree (test D) | §3.2 |

## 5. Turn-taking and gating

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| TURN-01 | The other person talks while Mozhi is playing the host's translation into the call | The echo gate drops their words; this is the cost of echo protection. The live screen shows a small "They spoke during your translation" note so the host can ask them to repeat | NEW |
| TURN-02 | The other person keeps talking while English plays to the host | Queued, not dropped; played in order | §5.2 |
| TURN-03 | The English queue grows past about 30 s | "Catching up…"; beyond the cap, the oldest segment shows as "[missed speech]" | §5.2 |
| TURN-04 | The host starts talking while their previous sentence is still being played into the call | The new sentence queues behind it; outgoing is also FIFO | NEW |
| TURN-05 | Both sides talk at once | Both directions run independently; each queues its own output | §5.2 |
| TURN-06 | Very short replies ("ok", "haan", "சரி", "hmm") | Under about 0.5 s or a single filler word: caption only, no voice, unless it's "yes"/"no" (spoken, because confirmations matter) | NEW |
| TURN-07 | The speaker pauses mid-sentence to think (common with verb-final Tamil/Hindi) | A 0.7 s pause ends the turn early and the translation may be odd. Acceptable for the MVP; the setup tip says "pause only at the end of a sentence". The end-of-turn silence can be tuned from 0.6 to 1.0 s in Settings | NEW |
| TURN-08 | Very long monologue (over 1 minute) | Split every ~8 s at a pause; each part is translated as it completes | §5.1 |
| TURN-09 | The host presses Pause mid-playback | Stop the outgoing playback at once; the rest of that sentence is dropped. Incoming translation keeps working while paused | NEW |
| TURN-10 | The host resumes after Pause | Nothing said during the pause is translated afterwards | NEW |

## 6. Recognition and translation content

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| CON-01 | STT returns empty text or just punctuation | Drop the turn silently; no caption, no voice | NEW |
| CON-02 | STT makes up words from noise (hallucination) | Drop results below Sarvam's confidence threshold if it provides one; otherwise captions let the host spot it | NEW |
| CON-03 | Code-mixed speech (Tanglish, Hinglish) | Sent as-is to Sarvam's code-mix-aware STT | §4.2 |
| CON-04 | The other side switches fully into English | Translating English as if it were Tamil gives an odd result. MVP: accept; captions show it. Auto-detection is P2 | — |
| CON-05 | The other side speaks a fourth language (e.g. Telugu) | Output is garbage; captions show it. If several turns come back with low confidence, the live screen suggests "Check the language they speak" | NEW |
| CON-06 | The host picked the wrong "They speak" language | Same detection as CON-05 | NEW |
| CON-07 | "You speak" and "They speak" are the same | The Before the call screen doesn't allow it | §4.1 |
| CON-08 | A glossary term is spoken but STT writes it differently (e.g. "SKU" transcribed in Tamil script) | The glossary also stores optional "heard as" spellings for matching. Can be added from a caption with one click ("Add to glossary") | NEW |
| CON-09 | The translator changes or drops a glossary placeholder | If any placeholder is missing after translation, retry once without placeholders, then re-insert the terms by position; flag the turn | NEW |
| CON-10 | A glossary term is part of a longer word | Whole-word matching only | §6.1 |
| CON-11 | Names and places | Leave them as transcribed; the host can add them to the glossary | §6.1 |
| CON-12 | Politeness level (Tamil formal vs informal, Hindi aap vs tum) | Always use the formal/respectful form in translations to the other side | NEW |
| CON-13 | English acronyms in Tamil/Hindi speech output (PO, MHE) | Use glossary "say it as" spellings if Bulbul mispronounces them | §6.1 |
| CON-14 | A sentence longer than Sarvam Translate's character limit | Split at sentence punctuation before translating | NEW |
| CON-15 | Offensive or inappropriate language | Translated faithfully; Mozhi doesn't censor | NEW |

## 7. Numbers, units and dates

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| NUM-01 | Numbers spoken as words ("twelve hundred", "ஆயிரத்து இருநூறு", "बारह सौ") | Normalised to digits for checking | §6.2 |
| NUM-02 | Lakh and crore vs million | Always shown in Indian grouping (12,00,000) with a tooltip in international format | NEW |
| NUM-03 | Source and translation disagree on a number | Flag the turn; warning outline on the chip; read-back card | §6.2 |
| NUM-04 | Several numbers in one turn | One read-back card listing all of them; Correct/Repeat apply to the whole card | NEW |
| NUM-05 | Ambiguous date ("03/04", "next Friday" said on a Friday) | Resolve to a full date using the call date. When unsure, read it back with the weekday and full date ("Friday, 3 April — correct?") | NEW |
| NUM-06 | No unit given ("send 500") | Keep as a bare number; don't guess a unit | NEW |
| NUM-07 | The host ignores the read-back card | It stays in the caption list as "Not confirmed"; it doesn't block the call; it's listed as unconfirmed in the summary | NEW |
| NUM-08 | "Repeat" pressed again and again | Spoken request at most twice per number; after that, the button reads "Ask in your own words" | NEW |
| NUM-09 | The other side answers the confirmation question ("ஆமாம்") | Translated as a normal turn; if it's a clear yes, the number is marked confirmed | NEW |
| NUM-10 | Read-back adds delay after every host sentence with a number | Spoken confirmation only for quantities, prices and dates, not for times of day or counts under 10 | NEW |
| NUM-11 | Number accuracy falls below 95% | PRD guardrail: setting to read back every turn with a number | §6.2 |

## 8. Network and Sarvam service

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| NET-01 | Sarvam down or no internet | Offline within 2 s; pass-through both ways; auto-recover | §7 |
| NET-02 | Sarvam slow, but not failing (e.g. 4–5 s per turn) | Keep translating; show "Slow connection" on the live screen if 3 turns in a row exceed 3 s | NEW |
| NET-03 | WebSocket drops in the middle of a turn | Reconnect, and resend that turn's buffered audio once; if that fails, drop the turn and show "Missed — ask them to repeat" | NEW |
| NET-04 | Rate limit (HTTP 429) | Retry with backoff up to 2 s total, then treat as NET-01 | NEW |
| NET-05 | Credits run out mid-call | Pass-through; banner "Your Sarvam credit has run out"; link to the dashboard | NEW |
| NET-06 | Corporate network or proxy blocks WebSockets | The pre-call check tests a WebSocket connection. If blocked, fall back to non-streaming STT (send each finished turn as a file), which adds about 0.5–1 s. If that's blocked too, block start | NEW |
| NET-07 | The service keeps going up and down | Wait for 10 s of good health before leaving pass-through, so it doesn't flap | NEW |
| NET-08 | Pass-through is active | The host hears the other side's own language, and the other side hears the host's own language. The banner says so plainly | §7 |

## 9. Call lifecycle

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| LIFE-01 | Mozhi isn't running but the call app's mic is still `CABLE Output` | The other side hears nothing. Mozhi can't detect this. The setup guide says "Start Mozhi before joining the call"; the after-call screen offers a one-click switch back to normal devices for non-Mozhi calls | NEW |
| LIFE-02 | The host ends the call in the call app but forgets Mozhi | After 3 minutes of no speech on either side, ask "Is the call over?"; after 5 more minutes, end the session automatically | NEW |
| LIFE-03 | The host presses End while a translation is still playing | Let the current sentence finish (up to 5 s), then end | NEW |
| LIFE-04 | Mozhi crashes mid-call | On next launch: restore any call app volume that was turned down (the original values are saved before changing them), and recover the partial transcript | NEW |
| LIFE-05 | Laptop speakers stay muted after the call | The after-call screen offers "Unmute laptop speakers" | NEW |
| LIFE-06 | A very long call (over 1 hour) | The transcript is split into chunks for the summary; summaries are merged | NEW |
| LIFE-07 | The summary fails (LLM error or invalid JSON) | Retry once; if it fails again, the transcript is still saved and the summary screen shows "Try again" | §6.6 |
| LIFE-08 | A call with no decisions, numbers or actions | The summary says "No decisions or action items were recorded" instead of empty cards | NEW |
| LIFE-09 | The consent line plays before the other person joins | The host starts it with a button on the live screen ("Play intro") if no incoming speech was heard in the first 10 s; otherwise it plays automatically when the first incoming speech is detected | NEW |

## 10. UI and accessibility

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| UI-01 | The compact window covers the call app | Draggable; remembers its position; can collapse to a small bar | NEW |
| UI-02 | High-DPI or scaled display (125–200%) | Layouts tested at 100%, 125% and 150% | NEW |
| UI-03 | Multiple monitors; the monitor is disconnected | The window moves back onto a visible screen | NEW |
| UI-04 | Tamil or Hindi text doesn't render correctly | Fonts are bundled (Anek Tamil, Anek Devanagari); nothing depends on system fonts | §10.3 |
| UI-05 | Very long captions | Wrap; older captions scroll; the newest is always visible | — |
| UI-06 | Keyboard-only use | All buttons reachable by Tab; Pause also has a global shortcut (Ctrl+Shift+M) | NEW |
| UI-07 | Dark mode | All screens and warnings checked in both themes | P5 |

## 11. Privacy, security and consent

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| PRI-01 | The API key appears in a log or crash report | A log filter removes it; tested in the definition of done | §11 |
| PRI-02 | A shared laptop; another Windows user | The key is encrypted with DPAPI per Windows user; transcripts sit in that user's `%APPDATA%` | §11 |
| PRI-03 | The host wants to delete a call | History has a Delete action that removes the folder | NEW |
| PRI-04 | The host wants to turn off the consent line | Not allowed to turn it off fully: the other side must be told. The host can choose to say it themselves instead (a "I'll tell them myself" option) | NEW |
| PRI-05 | Audio written to disk by accident (debug, temporary files) | Code review rule and a test that scans the app data folder after a call | §11 |

## 12. Cost

| ID | Scenario | Expected behaviour | Where |
| --- | --- | --- | --- |
| COST-01 | Constant background noise keeps VAD triggered, so STT runs all the time | CAP-03 hard cut, plus a warning if more than 80% of a minute is "speech" with no recognised words | NEW |
| COST-02 | The per-call cap is reached mid-call | Warn at 80%; at 100%, pass-through with a banner | §12 |
| COST-03 | The session is forgotten and left running | LIFE-02 auto-end | NEW |
| COST-04 | Cost estimate drifts from the actual Sarvam bill | The price table sits in one config file; compare with the dashboard after field calls | NEW |

## 13. Test coverage

Each edge case is tested in the phase that builds its feature:

| Phase | Edge cases to test |
| --- | --- |
| P1 Routing | SET-04, SET-08, SET-09, DEV-01, DEV-08, DEV-13, APP-01, APP-06, CAP-01, CAP-08 |
| P2 Outgoing | CON-01, CON-02, CON-14, TURN-04, TURN-07, NET-03 |
| P3 Incoming | CAP-03, CAP-04, CAP-07, TURN-01, TURN-02, TURN-03, TURN-05, TURN-06 |
| P4 Reliability and UI | SET-01–03, SET-05–07, SET-10–12, DEV-02–07, DEV-09–11, APP-02–05, NET-01–08, TURN-09–10, CON-05–07, LIFE-01–05, UI-01–06, PRI-01 |
| P5 P1 features | CON-08–13, NUM-01–11, LIFE-06–09, UI-07, PRI-03–05, COST-01–04 |
| P6 Field | Everything, again, in real calls; any new cases are added here |

---

## 14. Decisions needed

These cases are new. Each has a recommended default; confirm or change them.

| # | ID | Question | Recommended default |
| --- | --- | --- | --- |
| 1 | TURN-01 | The other person talks while Mozhi plays into the call: their words are dropped by the echo gate. Accept? | Accept; show "They spoke during your translation" |
| 2 | TURN-06 | Short fillers ("ok", "hmm"): voice or caption only? | Caption only, except yes/no |
| 3 | TURN-09/10 | Pause: stop outgoing playback at once? Keep incoming running? | Yes and yes |
| 4 | CON-12 | Politeness level in translations to the other side | Always formal/respectful |
| 5 | NUM-10 | Spoken confirmation after every host number? | Only quantities, prices and dates |
| 6 | NUM-08 | Limit "Repeat" requests? | Twice per number |
| 7 | LIFE-02 | Auto-end a forgotten session? | Ask after 3 min of silence, end after 5 more |
| 8 | LIFE-05 | Offer to unmute the laptop speakers after the call? | Yes |
| 9 | LIFE-09 | When to play the consent line | On first incoming speech, or by button |
| 10 | PRI-04 | Can the consent line be switched off? | No; the host may choose to say it themselves |
| 11 | DEV-06 / APP-02 / APP-03 | Setup guide tells the host to turn off auto-switch devices, strong noise suppression and auto mic volume in Zoom/Teams | Yes, as tips per app |
| 12 | NET-06 | If WebSockets are blocked, fall back to sending whole turns (slower)? | Yes |
| 13 | UI-06 | Global shortcut for Pause | Ctrl+Shift+M |
| 14 | SET-03 | Provide an "ask your IT team" note for VB-CABLE on corporate laptops | Yes |
