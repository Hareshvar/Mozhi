# Mozhi — Architecture

Dec 20, 2026 · Companion to [Mozhi_PRD.md](Mozhi_PRD.md)

This document describes how Mozhi is built: the audio routing, the translation pipelines, the turn-taking rules, the UI, storage, and how it all is packaged and tested. It covers every P0 and P1 requirement in the PRD for the Windows MVP.

---

## 1. Scope and source of truth

The PRD defines *what* Mozhi does. This document defines *how*. It also records the decisions made after the PRD was written (Dec 20, 2026). Where the two differ, this document is newer; the PRD will be updated to match.

**Decisions that change or extend the PRD**

| Topic | PRD says | Decided |
| --- | --- | --- |
| Platform | Windows and Mac | **Windows 10 2004+ / Windows 11 only.** Mac is v2. |
| Virtual audio | VB-Cable A + B (two cables) | **One free VB-CABLE** for the outgoing direction. Not bundled; the setup guide links to VB-Audio. VB-Cable A+B is not used. |
| Incoming capture | Call app speaker → virtual cable 2 | **Windows per-process loopback** (exclude Mozhi's own process tree). Call app speaker = laptop speakers, **muted at the device**. |
| Languages | Host speaks English; EN↔TA, EN↔HI; HI↔TA is P2 | **Either side picks English, Tamil or Hindi.** Any pair works, so Hindi ↔ Tamil (F15) moves into the build. |
| UI | PySide (Qt) or local web page | **Local web page** in a desktop window (pywebview). |
| Summary LLM | Sarvam-105B, or Gemini/Claude | **Sarvam**, behind a small interface so another provider (e.g. Groq) can be swapped in. |
| Scope | P0 for MVP, P1 soon after | **All P0 and P1** by the end of the project. |
| Call apps | Meet, Zoom, Teams, WhatsApp Desktop | **Google Meet first, then Zoom and Teams.** WhatsApp Desktop is set aside (Dec 20, 2026): its call audio cannot be captured by per-process loopback (3.6). |

---

## 2. System overview

Mozhi is one Python process. It owns two audio paths that run at the same time, a set of cloud calls to Sarvam, and a local web UI.

```mermaid
flowchart LR
    subgraph Host laptop
        MIC[Real microphone<br/>laptop or USB] --> OUT[Outgoing pipeline]
        OUT --> CABLE_IN[VB-CABLE<br/>'CABLE Input']
        CABLE_IN -.virtual wire.-> CABLE_OUT[VB-CABLE<br/>'CABLE Output']
        CABLE_OUT --> APP[Call app<br/>Meet / Zoom / Teams]
        APP --> SPK[Laptop speakers<br/>MUTED at device]
        APP -. process loopback<br/>before mute .-> IN[Incoming pipeline]
        IN --> HP[Headphones<br/>Bluetooth or USB]
        UI[Mozhi UI<br/>local web page] <--> CORE[Mozhi core]
        CORE --- OUT
        CORE --- IN
    end
    OUT <--> SARVAM[(Sarvam AI<br/>STT · Translate · TTS · LLM)]
    IN <--> SARVAM
    APP <--> NET((Internet)) <--> OTHER[Other person<br/>phone or laptop,<br/>nothing installed]
```

**What each side hears**

- The **call app** only ever receives the translated voice (its microphone is `CABLE Output`).
- The **host** only ever hears the translated reply (the call app plays into muted laptop speakers; Mozhi plays the translation into the headphones).
- The **other person** joins the call as usual and installs nothing.

---

## 3. Audio routing (Windows)

### 3.1 Outgoing: host → other person

1. Mozhi opens the host's **real microphone** directly, by device name (never the Windows default, which may be set to `CABLE Output`).
2. The outgoing pipeline translates each sentence and plays the voice into **`CABLE Input`**.
3. In the call app, the microphone is set to **`CABLE Output`**. The call app hears nothing but the translation.

### 3.2 Incoming: other person → host

1. In the call app, the speaker is set to the **laptop's built-in speakers**.
2. The host **mutes the laptop speakers at the device level** in Windows. Mute the device itself, not the app or session: session mute also silences the loopback capture.
3. Mozhi captures the call audio with **per-process loopback**:
   - `ActivateAudioInterfaceAsync` on `VAD\Process_Loopback`
   - `AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK`, mode `PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE`, target = Mozhi's own PID
   - Shared mode, `LOOPBACK | EVENTCALLBACK | AUTOCONVERTPCM`, 48 kHz 16-bit stereo, 20 ms buffer
4. Process loopback taps each app's stream **before** the endpoint's volume and mute, so the muted speakers still deliver full-level audio to Mozhi.
5. The incoming pipeline translates and plays the result **only to the headphones** (Mozhi's output device, chosen in Settings).

Because the capture excludes Mozhi's own process tree, Mozhi never hears its own output. No echo loop can form inside the laptop.

### 3.3 Known side effect: other apps are captured too

Exclude mode captures **every** process except Mozhi: music, YouTube, Outlook dings, Windows notification sounds. MVP handling:

- The setup guide asks the host to close other audio apps and turn on Windows **Do not disturb** during calls.
- During a call, Mozhi checks the audio sessions every second (`IAudioSessionManager2` + per-session `IAudioMeterInformation` peak). If any process that is not a known call app (`chrome`, `msedge`, `firefox`, `Zoom`, `ms-teams`/`Teams`, `WhatsApp`) is producing sound, the call screen shows **"Listening to: Spotify, Outlook"**.
  - Sessions are read from **every** active output device, not just the Windows default: the call app plays to the laptop speakers while the default is often the headphones.
  - A session counts as a call app if its own process **or any parent** is one. WhatsApp Desktop (`WhatsApp.Root`) and new Teams (`ms-teams`) play audio from child `msedgewebview2` processes.
  - Windows notification sounds (process ID 0) are listed as "Windows sounds".
- Windows reports sound per app, not per browser tab, so a second Chrome tab playing audio cannot be told apart from Meet. The setup guide covers this.
- **Later improvement:** include mode targeting only the call app's process tree.

### 3.4 Wired-headphone fallback

With many wired 3.5 mm jacks, the headphones and the laptop speakers are **the same Windows endpoint**. Muting it would mute Mozhi too.

- **Detection:** compare the endpoint ID of Mozhi's output device with the endpoint the host marked as "laptop speakers".
- **Fallback:**
  1. Leave the endpoint unmuted.
  2. Turn the call app's **session volume down to 15%** (`ISimpleAudioVolume`).
  3. Apply **+16.5 dB** (= 20·log10(1/0.15)) to the captured audio before VAD and STT, so recognition sees normal levels.
- **Warning shown to the host:** "With wired headphones you'll hear the other person faintly under the translation. Use Bluetooth or USB headphones to hear only the translation."
- Turning down Chrome for Meet turns down all Chrome tabs. Accepted for the MVP.
- On call end, Mozhi restores the session volume to its earlier value.

### 3.5 Microphone choice and Bluetooth hands-free

If the host picks a Bluetooth headset's microphone, Windows switches the headset to its hands-free profile: mono, narrowband, and the English playback sounds muffled.

- The setup guide says: use the **laptop's built-in mic or a USB headset mic**, not the Bluetooth headset mic.
- **Detection:** a capture endpoint whose device enumerator is `BTHHFENUM` (Bluetooth hands-free), with a name check ("Hands-Free") as a backup. If one is selected as Mozhi's mic, Mozhi shows a warning in Settings and in the pre-call check.

### 3.6 WhatsApp Desktop (set aside)

**Decision (Dec 20, 2026):** WhatsApp Desktop is not supported for now. Google Meet is the primary app, then Zoom and Teams.

What Phase 1 found (`tools/routing_tests.py whatsapp`, WhatsApp Desktop 2.2649, a Microsoft Store app):

- **Device settings work.** WhatsApp has its own mic and speaker settings, so it is set up like Meet (mic = `CABLE Output`, speaker = laptop speakers). No Windows-default changes are needed.
- **Outgoing works.** The other phone heard Mozhi's sentence played into `CABLE Input`.
- **Incoming fails with process loopback.**
  - WhatsApp's own session meter showed the other person's voice at −9 dBFS on the laptop speakers.
  - Process loopback heard nothing, in both exclude mode (everything but Mozhi, −99.6 dBFS) and include mode targeting WhatsApp's own process tree (−99.7 dBFS).
  - WhatsApp's call audio apparently bypasses the path that per-process loopback taps.
- **A route that works, if WhatsApp comes back:** standard **endpoint loopback** of the laptop-speakers endpoint captured WhatsApp at full level. It worked unmuted (−22.3 dBFS), muted (−13.6 dBFS) and at volume 0 (−21.2 dBFS), with speech varying between takes.
  - Mozhi never plays to the laptop speakers, so this capture cannot hear Mozhi either.
  - The same route is the fallback if Zoom or Teams show the same problem in Phase 4 (16).

### 3.7 Audio formats

| Stream | Captured / played as | Processed as |
| --- | --- | --- |
| Real mic | Device native (usually 48 kHz) | 16 kHz mono float for VAD and STT |
| Process loopback | 48 kHz 16-bit stereo | Downmix → 16 kHz mono (and +16.5 dB in the wired fallback) |
| TTS output | Sarvam's output rate | Resampled to the device rate (`CABLE Input` or headphones) |

Resampling uses a high-quality polyphase resampler (`scipy.signal.resample_poly` or `soxr`).

### 3.8 Routing test results (this laptop)

Run with `tools/routing_tests.py` (modes `check`, `synthetic`, `call`, and `whatsapp` for the set-aside WhatsApp check; JSON logs in `logs/`).

**Synthetic (Dec 20, 2026, Phase 1).** A stand-in call app (`tone_source.py`, outside Mozhi's process tree) played a 440 Hz tone at −20 dBFS peak (−23.0 dBFS RMS) on the laptop speakers. Mozhi played its own tones into `CABLE Input` (1 kHz, −20 dBFS) and the AirPods (1.3 kHz, −40 dBFS).

| Test | Check | Result |
| --- | --- | --- |
| A | Speakers muted at the device: full level in the loopback? | **Pass.** −23.0 dBFS muted = −23.0 dBFS unmuted |
| B | Volume 0 instead of mute | **Pass.** −23.0 dBFS |
| D | Mozhi's own output never in the capture | **Pass.** Mozhi's CABLE tone −147.9 dBFS and headphone tone −146.0 dBFS (absent); call tone present. Control (capturing only Mozhi): CABLE tone −23.0, headphone tone −43.0 dBFS, as played |
| Wired fallback | Session at 15%, then +16.5 dB | **Pass.** −39.5 dBFS ducked → −23.0 dBFS after gain (0.00 dB off) |
| "Listening to" | A non-call app making sound is named | **Pass.** The stand-in (`pythonw`) was listed |

**Device check.**
- VB-CABLE has both ends present; the extra `CABLE In 16ch` device is ignored.
- AirPods headphones show as `BTHENUM`, and the AirPods mic as `BTHHFENUM` (flagged as Bluetooth hands-free).
- The 3.5 mm jack (`Headphones (Realtek(R) Audio)`) is a **separate endpoint** from the speakers on this laptop, so the wired fallback is not needed here. It is still built for laptops that share one endpoint.

**Found during Phase 1.**
- The Windows default *communications* mic was the AirPods headset mic. A call app left on "Default" would pick it and push the AirPods into hands-free mode. The setup guide must pick `CABLE Output` explicitly in each call app.
- Re-scanning devices restarts PortAudio, which silently kills every open audio stream. Mozhi's streams register when they are created, and re-scans are skipped while any is open. A device change during a call is therefore handled by the device monitor (Phase 4), not by a re-scan.

**Real Google Meet call (Dec 20, 2026).** Meet in Chrome on the laptop (mic = `CABLE Output`, speaker = laptop speakers), with a phone joined as the other side. Levels are for speech (the 90th percentile of 100 ms frames).

| Test | Result |
| --- | --- |
| A | **Pass.** −17.3 dBFS unmuted vs −18.4 dBFS muted; nothing heard from the speakers while muted |
| D | **Pass.** Call audio −16.3 dBFS. Mozhi's CABLE tone stood out +0.6 dB and its headphone tone −3.0 dB above neighbouring frequencies (present would be ≥ 10 dB) |
| C, AirPods (Bluetooth) | **Pass.** Heard in the AirPods only |
| C, wired 3.5 mm | **Pass.** Heard in the headphones only; separate endpoint from the speakers |
| C, USB | Not run (no USB headphones) |
| Outgoing path | **Pass.** `CABLE Output` −19.7 dBFS; the phone heard the sentence clearly |
| "Listening to" | **Pass.** Media Player was named |
| Wired fallback with Chrome | Information only: −18.3 dBFS normal, −31.7 dBFS ducked, −15.2 dBFS after +16.5 dB. Speech differs between takes, so the ±1 dB check is the synthetic one |

**Lessons from the real call.**
- **AirPods with an iPhone** switch to the phone when the phone joins a call. In the first run the line played into AirPods that were no longer connected to the laptop. The setup guide and the pre-call check must confirm the headphones are connected to the laptop, and the device monitor (Phase 4) should catch them leaving mid-call.
- **Measuring a tone under speech:** speech at −17 dBFS puts −55 to −65 dBFS into any narrow band, so a fixed level threshold reads speech as a tone. Test D now judges how far the tone stands out from neighbouring frequencies (`levels.tone_prominence_db`).
- Chrome also had an audio session on the AirPods (another tab or a Meet sound). Meet's call audio went to the laptop speakers as set.

**WhatsApp Desktop:** device settings and outgoing work; incoming cannot be captured with process loopback. Set aside; see 3.6.

---

## 4. Translation pipelines

Both directions use the same pipeline class, set up with a source language, a target language, an input stream and an output device.

```
audio frames → resample → VAD segmenter → recognise (+ translate) → glossary → number check → TTS → playback
                                                       │
                                                       └→ captions, transcript, metrics
```

### 4.1 Language routing

The host picks **You speak** and the other side's **They speak** from English, Tamil and Hindi; the two must differ. Each direction picks its steps from one rule:

> If the target is English, use Sarvam's one-step **speech-to-text-translate**. Otherwise use **speech-to-text** in the source language, then **Translate** to the target.

| Host speaks | They speak | Outgoing (host → them) | Incoming (them → host) |
| --- | --- | --- | --- |
| English | Tamil | STT (en) → Translate en→ta → TTS ta | STT-translate (ta→en) → TTS en |
| English | Hindi | STT (en) → Translate en→hi → TTS hi | STT-translate (hi→en) → TTS en |
| Tamil | English | STT-translate (ta→en) → TTS en | STT (en) → Translate en→ta → TTS ta |
| Hindi | English | STT-translate (hi→en) → TTS en | STT (en) → Translate en→hi → TTS hi |
| Tamil | Hindi | STT (ta) → Translate ta→hi → TTS hi | STT (hi) → Translate hi→ta → TTS ta |
| Hindi | Tamil | STT (hi) → Translate hi→ta → TTS ta | STT (ta) → Translate ta→hi → TTS hi |

Hindi ↔ Tamil uses Sarvam Translate directly, with no English in the middle.

Even when STT-translate is used, the original-language text is still needed for captions and the transcript. If the one-step mode does not return it, a plain STT call runs in parallel on the same audio. It feeds only the captions, so it does not add to the delay of the voice.

**Built (Phase 3):** translate mode's final is English only, and its partials can miss the last words, so the parallel caption-only STT call is on by default for directions into English. It adds ₹0.49 per minute of the other person's speech. Offline, the caption gave the full sentence with punctuation ("இன்னைக்கு 450 பாக்ஸஸ் வந்துச்சு. ஆனா 30 பாக்ஸஸ் டேமேஜ் ஆயிருக்கு.") and the voice never waited for it.

### 4.2 Sarvam services

| Step | Service | Notes |
| --- | --- | --- |
| Speech-to-text | Sarvam **Saaras**, streaming WebSocket | Indian accents, code-mixing (Hinglish, Tanglish) |
| Speech-to-text-translate | Saaras **translate mode** | Speech straight to English text |
| Translate | Sarvam **Translate** (Mayura / Sarvam-Translate) | Any pair among en, ta, hi |
| Text-to-speech | **Bulbul v4 Flash**, streaming | First audio in under 250 ms; voice chosen per language |
| After-call summary | **Sarvam LLM** (Sarvam-105B) | After the call only, never in the live path |

All Sarvam calls sit behind one client module (`mozhi/sarvam/client.py`), so the rest of the app does not depend on Sarvam's API shapes.

**Confirmed against Sarvam's docs and live calls (20 Dec 2026).** Auth is the `api-subscription-key` header. Language codes: `en-IN`, `ta-IN`, `hi-IN`.

| Step | Endpoint and settings used |
| --- | --- |
| STT and STT-translate | `wss://api.sarvam.ai/speech-to-text-realtime/ws`, model `saaras:v4`, `mode=transcribe` or `translate`, `endpointing=manual`, 16 kHz `linear16`. Mozhi sends `speech_start`, base64 PCM in ~100 ms `audio_input` messages, then `speech_end`; the server answers `transcript.partial` and `transcript.final`. The socket closes after 60 s with no audio |
| Translate | `POST /translate`, model `mayura:v1`, `mode=modern-colloquial` (up to 1000 characters) |
| TTS | `POST /text-to-speech/stream`, model `bulbul:v4-flash`, `output_audio_codec=linear16`, 24 kHz. The body is raw 16-bit PCM, played as it arrives |

**Findings.**
- **Translate mode gives English only in the final result.** Its partial results are in the source language, so captions can use them; the parallel STT call in 4.1 is needed only if the transcript must hold the exact original sentence.
- **Translation style:** on a business sentence ("1,200 units of racking to the dock by Friday"), `mayura:v1` in `modern-colloquial` mode gave natural spoken Tamil that keeps English trade words (units, dock, racking), as people say them. `formal` mode turned "units" into a literal Tamil word, and `sarvam-translate:v1` translated "dock" as a ship dock. Default: `mayura:v1`, `modern-colloquial`.
- **Voices:** Bulbul v4 Flash Tamil voices are `aravind_ta_ads`, `aravind_ta_suspense`, `gokul_ta_narration` and `vijay_ta_narration`; any voice can speak any of the three languages.

**Measured (warm connection, from India):**

| Stage | Measured |
| --- | --- |
| STT final after `speech_end` | 170–230 ms (WebSocket connect: ~200 ms warm, ~580 ms cold) |
| Translate | 700–820 ms |
| TTS first audio | 140–190 ms |

### 4.3 Streaming strategy

- **STT:** a WebSocket session opens when VAD detects speech starting. Frames are streamed while the person speaks. On end-of-turn, Mozhi sends a flush/end signal and waits for the final transcript. Most of the recognition happens *during* speech, so little is left after the pause.
- **Translate:** one request per finished sentence.
- **TTS:** streamed. Playback starts on the first audio chunk, not after the whole clip.
- **Connections** are kept warm (one HTTP session, WebSocket opened at call start) to avoid handshake delay on each turn.

### 4.4 Latency budget (target: voice starts within 3 s, 90% of turns)

| Stage | Budget |
| --- | --- |
| End-of-turn silence (VAD) | 0.7 s |
| Final STT result after flush | ≤ 0.6 s |
| Translate | ≤ 0.5 s |
| TTS first audio | ≤ 0.3 s |
| Resample, queue, device buffer | ≤ 0.2 s |
| **Total** | **≤ 2.3 s**, leaving ~0.7 s for network spikes |

Every turn logs timestamps (speech end, STT final, translate done, TTS first byte, playback start) so the metric in the PRD can be measured.

**Measured in Phase 2** (offline, English → Tamil, 6 turns): VAD wait 0.70 s, STT 0.13–0.24 s, Translate 0.59–0.75 s, TTS first audio 0.15–0.21 s. Voice started a median **1.75 s** after speech ended (90th percentile 2.34 s). Translate runs over its 0.5 s budget, but STT and TTS run well under theirs, so the total is still about 0.5 s under budget. When the person starts the next sentence quickly, its translation waits for the previous one to finish playing; that waiting is counted in the delay.

---

## 5. Turn-taking and gating

### 5.1 Voice activity detection

- **Silero VAD**, ONNX model run with `onnxruntime` (no PyTorch in the shipped app). 16 kHz, 512-sample (32 ms) frames.
- **Start of speech:** probability ≥ 0.5 for 3 frames running (~100 ms), with 300 ms of pre-roll kept so the first word isn't clipped.
- **End of turn:** below the threshold for **0.7 s**.
- **Long turns, sentence by sentence:** after 8 s of continuous speech, the next pause of ≥ 300 ms cuts a segment. STT sentence boundaries are used when the stream provides them.
- One VAD instance per direction.

### 5.2 Gating rules

| Rule | Why |
| --- | --- |
| **Ignore incoming capture while Mozhi plays Tamil/Hindi (or any outgoing voice) into the call, plus a ~1 s tail** | If the other person is on speakerphone, Mozhi's voice can leak into their mic and come back through the call. Without the gate, Mozhi would translate its own translation. The tail covers network delay. |
| **Queue, don't drop, incoming speech while English plays in the headphones** | The other person may keep talking. Their words are kept and translated in order. |
| **Queue cap: ~30 s of speech** | If the queue backs up, the UI shows "Catching up…". Above the cap, the oldest *untranslated audio* is summarised as "[missed speech]" in the captions rather than played very late. |
| **Echo text check (backup)** | An incoming sentence whose translation nearly repeats something the host said in the last 10 s is dropped, not played. Catches echo that arrives after the gate's tail. |
| **Pause button (F9)** | Stops listening, drops anything queued, and sends nothing into the call (Phase 4). The host can talk to someone in the room without it reaching the call. |

There is no gate needed for Mozhi's own English playback: process loopback already excludes Mozhi's output (test D).

**How it is built (Phase 3, `engine/gating.py`):**
- **Gate:** while the outgoing voice has audio queued for `CABLE Input`, or played sound in the last 1 s, the incoming capture is replaced with silence. VAD hears a pause, so an incoming turn in progress simply ends.
- **Echo text check, measured with real Sarvam round trips** (Mozhi's Tamil sent back through STT-translate): echoed sentences scored 0.57–1.00 word similarity with what the host said, and unrelated sentences at most 0.27. But a real reply that repeats the host ("Can you send the truck at 10 AM tomorrow morning?" after "Okay, send the truck at ten tomorrow morning") scored 0.67. Dropping a real reply loses information; a missed echo only replays the host's own words in their headphones (no loop, as the English never goes into the call). So the threshold is **0.8**: near-word-for-word echoes only.
- **Echo-aware gate (Phase 4, built):** the always-on gate threw away the other person's words whenever they talked over the outgoing voice (80 s silenced in a 2.5-minute test call). Echo cannot loop (the incoming translation only goes to the headphones), so losing real speech is the worse failure. Now the gate is **off by default**:
  - `OutgoingTap` wraps `CABLE Input` and records the loudness envelope (20 ms frames, dB) of everything Mozhi plays into the call, stamped with when it will actually play (now + audio already queued). The incoming capture's envelope is recorded before any gating.
  - After each stretch of outgoing voice (at least 1 s; the last 12 s of longer ones), once 1.5 s more has arrived, the two envelopes are correlated at delays of 0.2–1.5 s.
  - Synthetic tests: an echo (band-limited, −16 dB, plus noise) scores 0.89–0.93 at every delay; unrelated speech or silence at most 0.33. The threshold is **0.55**. If the far side talks over the echo, their voice dominates and the score drops to about 0.3: the gate stays off and their words are kept, which is the point.
  - Score ≥ 0.55: the gate switches on (silence during outgoing playback + 1 s, the Phase 3 rule) and the host sees "Echo from their side: ask them to lower the speaker volume or use earphones". Three clean stretches in a row switch it off again.
  - Incoming turns that overlap outgoing playback (or its next 1.5 s) get a stricter echo text check, 0.6; other turns keep 0.8.
  - Dropped turns still show in captions and the transcript with a note. `--echo-gate always|never` in `tools/run_call.py` for testing. The threshold is to be tuned in a live speakerphone call.
- **Queue cap:** when a turn is ready to speak, if the audio still queued plus all speech waiting is over 30 s, that turn is skipped and marked "[missed speech]" (its words stay in the captions and transcript). A lone turn with nothing queued ahead is never skipped, however long. "Catching up…" shows while more than one turn is waiting.

### 5.3 Per-direction state machine

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Listening: speech start (VAD)
    Listening --> Processing: 0.7 s silence / sentence cut
    Processing --> Speaking: TTS first audio
    Speaking --> Idle: playback done
    Speaking --> Processing: next queued segment
    Idle --> Paused: host presses Pause
    Paused --> Idle: host resumes
    Processing --> Offline: service error / timeout
    Offline --> Idle: service back
```

The incoming direction also has a **Gated** flag. While the flag is set, captured frames are replaced with silence before VAD. It is set while the outgoing direction is *Speaking*, and for 1 s after, **but only while echo has been detected** (§5.2). The **Offline** state is pass-through on both sides (§7).

---

## 6. Feature modules

### 6.1 Glossary (F10)

Built in `features/glossary.py`.

- **Storage:** the saved list is in `glossary.json` and applies to every call. Per-call words are added on the "Before the call" screen. A saved word and a per-call word with the same name are merged, never duplicated.
- **Each term can carry two extras:**
  - **say it as:** a spelling for the voice only ("S K U").
  - **heard as:** other spellings speech-to-text may write for it ("கோயம்புத்தூர்", "कोयंबटूर"), so the term is still matched.
- **Matching:**
  - Case-insensitive, on whole words, longest term first.
  - A Tamil word keeps its case ending. "கோயம்புத்தூருக்கு" is matched even though the vowel sign replaces the final virama, and the ending is kept after a hyphen: "Coimbatore-க்கு". That is the form Sarvam and readers use for an English word with a Tamil ending.
- **Placeholders:** they look like product codes ("XQ1").
  - Probe on 21 Dec 2026 (en→ta, en→hi, ta→hi, hi→ta): "XQ1" survived 4 of 4. "[[1]]" and "ZZ1ZZ" each survived 3 of 4. "⟦G1⟧" made the Tamil worse.
  - Sarvam Translate has no glossary or do-not-translate field, so placeholders stay.
- **Which comes first depends on the source language** (live test, 21 Dec 2026):
  - **From English:** placeholders first. Sarvam keeps them and translates well around them. If one is lost, Mozhi translates again plainly.
  - **From Tamil or Hindi:** a plain translation first, then a check that every term came through, in any of its spellings. With placeholders, ta→hi garbled the meaning in every form tried (hyphen, glued, bare), while the plain translation was right and already kept the names. Placeholders are only the fallback. If both tries lose a term, Mozhi keeps the one that lost fewer.
- **If a term is still lost**, the turn is flagged ("glossary: SKU may have been translated").
- **Into English** there is no translate step, because speech goes straight to English. There the glossary fixes spelling instead: every heard-as spelling and capitalisation becomes the term as written.
- **Live round trip:** 3 rounds × 6 directions with three terms ("Murugan Steels", "Coimbatore", "SKU"). Into English went through the real path, Bulbul speech then STT-translate.
  - Result: 17 of 18 kept every term.
  - The one miss was hi→ta losing "SKU 4471" in 1 of 3 tries. It was flagged on screen, and the number check also catches the lost 4471.

### 6.2 Number read-back (F11)

Built in `features/numbers.py` and `features/readback.py`.

**Detection.** On every turn, Mozhi pulls numbers, units, prices and dates from both the source text and the translation:
- Digits, Indian grouping (1,20,000), lakh and crore, "k", "dozen".
- Number words in English, Tamil (with sandhi forms such as இருபத்தஞ்சு) and Hindi (1–99, हज़ार, लाख, करोड़, and डेढ़ / ढाई / साढ़े / सवा / पौने).
- Currency (₹, rupees, ரூபாய், रुपये), percentages, and units (units, pieces, boxes, kg, tonnes, mm, m, ft, pallets…).
- Dates and times, including relative ones: tomorrow, நாளைக்கு, परसों, Friday, வெள்ளிக்கிழமை, "4 in the evening".

Values are normalised (`1,200 units`, `₹5,82,000`, `Fri, 25 Dec`, `4:00 PM`).

**Digits before translating.** Number words of 10 and above are rewritten as digits before Translate ("ஆயிரத்து இருநூறு பீஸுக்கு" → "1200-க்கு பீஸ்"). Live test on 21 Dec 2026, 114 sentences × 2 target languages = 228 translations:

| Run | Translations with every number intact |
| --- | --- |
| Raw text sent | 212 of 228 |
| Digits sent | 228 of 228 (after two parser fixes) |

In the raw run, Sarvam itself changed numbers 10 times: 5,82,000 → 5,80,000 four times, 1,200 → 2000 twice, "150" became "a hundred", "12 boxes" became "11 o'clock" twice, and ढाई came out in Telugu script.

**Extraction accuracy:** 171 of 171 values (100%) on the 114-sentence set (`tests/data/number_set.json`, `tools/number_accuracy.py`).

**Cross-check.** The values that matter are compared between source and translation: money, percentages, dates, times, and anything 10 or above. Small counts are left out because the two languages phrase them differently. A disagreement is flagged on the caption ("Number check: said 5,82,000, translated 5,80,000") and outlines the number chip.

**Numbers the other side says.** A card appears for the host: "Did they say **1,200 boxes**?" A number lost in translation is added to the card from their own words.
- **Correct** confirms the number.
- **Repeat** says a short request into the call, in their language. It can be used twice per card. If it can't be said (Mozhi is paused or offline), the card says "Ask in your own words".

**Numbers the host says.** The confirmation question is added to the end of the translated sentence ("…1,200 யூனிட். சரியா?"). The other person's next turn answers it: a clear yes in en/ta/hi within 45 s confirms it.

**After the call.** Each turn stores its numbers and read-back state. Cards never answered are marked "not confirmed". The summary takes "confirmed" from these states, never from the LLM.

**Guardrail from the PRD.** The "Read back every number" setting also includes times of day and small counts.

### 6.3 "Translating…" cue (F13)

- **On screen:** a status pill ("Translating…") with a kolam-loop loader.
- **For the other person**, who can't see the screen: a short, soft tone (about 150 ms) is played into `CABLE Input` when Mozhi starts processing the host's turn. They know a translation is on the way. It can be turned off in Settings.

### 6.4 Consent intro line (F22, from PRD risks)

One line, in the other person's language: "This call is being translated by Mozhi, an AI translator."
- **When it plays:** when the other person **first speaks**, not when Mozhi starts. At start they may not have joined yet, and a line nobody hears doesn't count as consent. It plays after their first sentence's translation.
- **Not while paused or offline.** The live window then shows **Play intro** for later.
- **"I'll tell them myself"** in Settings turns the automatic line off. The live window still offers **Say it now**.
- It is generated with TTS when it plays, like any turn: the first audio arrives in about 0.3 s, so no cache is needed. The echo filter learns the line, so Mozhi doesn't translate its own words back.

### 6.5 Voice choice (F14)

Sarvam's Bulbul v4 Flash list has about 220 voices. Only four are made for Tamil, and all four are male (vijay_ta_narration, aravind_ta_ads, aravind_ta_suspense, gokul_ta_narration). Sarvam gives no gender field, so gender is taken from the voice name.

Female voices made for other languages were checked speaking Tamil, Hindi and English, and all three work:

| Voice | Made for |
| --- | --- |
| simran_en_conversation | English |
| ishita_en_customer | English |
| ritu_hi_conversation | Hindi |
| roopa_hi_conversational | Hindi |
| kavitha_te_conversation | Telugu |

Male: shubh_enhi_ads and rahul_hi_conversational also work in all three languages.

Settings and setup list 11 voices per language, grouped Male and Female, each with a preview. A voice made for another language is marked "(Hindi voice)" and so on. The note says there is no female Tamil voice yet.

### 6.6 After-call summary (F12)

Built in `features/summary.py`, with sarvam-105b through `POST /v1/chat/completions` (JSON mode, low reasoning). It costs about ₹0.02 per call (₹10 per 1M input tokens, ₹25 per 1M output tokens).

1. **When:** on End, if the call had turns and the setting is on. It runs in the background, and the After the call screen shows "Writing the summary…". **Try again** reruns it.
2. **Prompt:** the transcript lines (what was said and how the other side heard it, plus read-back confirmations and number warnings), the call date, and the two languages. Announcements are left out. Calls over 24,000 characters are split into parts and the parts merged.
3. **The LLM returns:**
   ```json
   {
     "decisions":    [{"text": "...", "text_other": "..."}],
     "numbers":      [{"label": "...", "label_other": "...", "value": "...", "confirmed": false}],
     "action_items": [{"text": "...", "text_other": "...", "owner": "host|other|name", "due": "YYYY-MM-DD", "when_said": "tomorrow"}]
   }
   ```
4. **Checked in code, not trusted:**
   - **"Confirmed"** comes from the call's read-back, not the LLM.
   - **A number nobody said** is marked "check" ("Not heard on the call: 7%").
   - **Read-back numbers the LLM left out** are added: confirmed ones as "Confirmed on the call", the others as "Said on the call, not confirmed".
   - **Due dates** are worked out by Mozhi's own date parser from `when_said` ("tomorrow", "this evening"). A date before the call or over a year away is dropped. The LLM left dates out or got the year wrong in about 1 run in 5.
   - **Language check:** every field must be in its language. Tamil and Hindi may carry English trade words but need their own script and never the other Indian script. Swapped fields are swapped back. Otherwise the LLM is asked once more, and as a last resort Sarvam Translate redoes the field, kept only if every number survives.
   - **An unreadable or empty reply** is asked again once.
5. **Accuracy:** 3 test transcripts (`tests/data/summary_calls.json`: en↔ta textile order, en↔hi freight quote, ta↔hi spice order) scored by `tools/summary_accuracy.py`. A run passes when every expected number and owner/due pair is present, nothing forbidden appears, and every field is in its language.

   | Version | Runs passed |
   | --- | --- |
   | First prompt (low / medium / high reasoning) | 5, 6 and 5 of 9 |
   | Final: code checks above, plus the owner rule ("the person asked is the owner") | 12 of 12, at low reasoning |

   Medium or high reasoning did not help.
6. **Copy for WhatsApp:** plain text with `*bold*` headings, the host's language first, then the other's, with ✓ for confirmed numbers and ⚠ for ones to check. **Save transcript** writes Markdown with the summary at the top.
7. **The provider** sits behind the `SummaryProvider` interface (`name`, `complete(system, user)`, optional `translate`), so Groq or another LLM is a drop-in.

### 6.7 Captions and transcript (F7)

- Each finished turn is pushed to the UI as one caption: speaker, time, original text, translation, number chips.
- Partial STT results can be shown in a faded style while the person is still speaking.
- The transcript is written to disk as the call goes. A crash loses at most the current turn.

---

## 7. Reliability and failure handling (F21)

| Failure | Detected by | What Mozhi does |
| --- | --- | --- |
| Sarvam slow or down | No STT final within 2 s of the flush, HTTP or WebSocket error, or missed heartbeat | Status pill → **Offline** within 2 s. **Pass-through:** the real mic is routed straight to `CABLE Input`, and the captured call audio straight to the headphones, so the call is never silent. Mozhi retries in the background with backoff and switches back automatically. |
| Network loss | Same as above | Same as above |
| VB-CABLE missing | Device check at launch and before each call | Pre-call check blocks start and links to the setup step |
| Headphones disconnected mid-call | Device-change notification (`IMMNotificationClient`) | Translation pauses and a banner asks the host to reconnect. It never falls back to the laptop speakers, which would leak sound into the mic. |
| Laptop speakers unmuted mid-call | Endpoint volume notification | Banner: "Your laptop speakers are on. The other person's voice may be heard in the room." One-click re-mute |
| Loopback activation fails (old Windows build) | Error at activation | Setup states Windows 10 2004+ is needed; blocks start |
| Bluetooth hands-free mic selected | Enumerator check | Warning, with a one-click switch to the built-in mic |

Pass-through and the warning flow are tested by killing the network during a test call.

**How it is built (Phase 4, `engine/session.py`, `engine/pipeline.py`):**
- Each pipeline has a mode: translating, paused or pass-through. Leaving "translating" drops every turn not yet spoken (marked `paused` or `offline` in the transcript), stops the voice in progress, and closes their STT sockets. In pass-through the source audio is resampled to 24 kHz and played straight to the sink, kept within 0.4 s of live.
- **Offline** when: a turn has no STT final 2 s after its speech ended, the STT socket isn't open 3 s after speech started, a turn fails with a network-type error, or the heartbeat (a free `GET` to Sarvam every 10 s, 2 s timeout) fails. Not for a single bad request (HTTP 400).
- **Recovery:** probes after 1, 2, 4, 8, then every 15 s: Sarvam answers and an STT socket opens (both free). Then both sides go back to translating. If the host had paused, the outgoing side stays paused through Offline (their mic never goes into the call while paused).
- **Device monitor:** a 1 s poll on a COM worker thread rather than `IMMNotificationClient` callbacks: endpoint state of the headphones, mute of the laptop speakers, the "Listening to" session scan, and the call app's own devices (§8). Simpler than COM callbacks, and well inside the 2 s the host would notice.
- **Headphones gone:** both sides pause and a banner asks the host to reconnect; nothing is ever routed to the speakers. When they come back, a new output stream is opened. If that fails (PortAudio's device list can't be refreshed while other streams are open), the banner says to end and restart the call.
- **Pause (F9)** pauses only the outgoing side, so the host still hears the other person translated.

---

## 8. Pre-call routing check (F20)

Runs when the host presses **Start translating**, and from Settings. Each item is pass, warn or block:

| Check | Fail state |
| --- | --- |
| VB-CABLE (`CABLE Input`, `CABLE Output`) present | Block |
| Mozhi output device present and not the laptop speakers | Block |
| Laptop speakers endpoint muted | Warn, with a one-click mute |
| Headphones and speakers are the same endpoint | Warn, and use the wired fallback (3.4) |
| Mozhi mic is a Bluetooth hands-free endpoint | Warn |
| Other apps producing sound | Warn, listing them |
| Sarvam key present and valid (cheap test call) | Block |
| Windows build supports process loopback | Block |

Mozhi cannot read the call app's own device settings directly, but it can **infer them from Windows' audio sessions**: which endpoint the call app is capturing from, and which it is playing to. Added after the first Phase 3 call (20 Dec 2026), where Meet's speaker was set to `CABLE Input` and its mic left on the laptop mic, so the other person heard the host's raw English and none of the Tamil:

| Check (during the call, once the call app has opened its audio) | Fail state |
| --- | --- |
| Call app capturing from anything other than `CABLE Output` | Block-level warning: "Meet is using your real microphone. Set Meet's microphone to CABLE Output." |
| Call app playing into `CABLE Input` | Warning: "Meet's speaker is set to CABLE Input. Set it to your laptop speakers." |
| Call app playing into Mozhi's headphones (not with wired headphones) | Warning: "Meet is playing into your headphones, so you hear them untranslated too." Added after the first Phase 4 call (21 Dec 2026): Meet's speaker on "Default" followed Windows' default output, the AirPods |

**Default devices during a call (added 21 Dec 2026, `audio/defaults.py`):** call apps left on "Default" follow Windows' defaults, so for the length of a call Mozhi sets Windows' default output to the laptop speakers and its default microphone to `CABLE Output` (all three roles), and puts the previous defaults back at the end. Mozhi opens its own devices by name, so it isn't affected. The previous defaults are also saved to `restore_defaults.json` and restored at the next start if Mozhi crashes mid-call. On by default; a toggle in Settings. Mozhi can't change Meet's own device choices (they live inside the browser page); with this switch, "Default" in Meet is enough.

The setup guide and the 30-second sound test cover the rest.

**How it is built (Phase 4, `engine/precheck.py`):** `evaluate(facts)` holds the rules and is unit-tested with made-up device lists; `gather_facts()` reads Windows and Sarvam. The **key check translates "Hi" (2 characters, about ₹0.004)**: opening an STT socket is free but doesn't check the key (Sarvam accepts the socket and refuses a wrong key only later). The live window repeats the speakers, headphones and call-app checks every second during the call.

---

## 9. Setup guide (F8)

Shown on first run; can be reopened from Settings. Steps:

1. **Sarvam API key.** Paste the key; Mozhi checks it.
2. **Install VB-CABLE.** A button opens VB-Audio's download page. Mozhi checks for the device and ticks the step when it appears. VB-CABLE is not bundled.
3. **Headphones.** Connect Bluetooth or USB headphones and pick them as Mozhi's output. Mozhi warns about the wired 3.5 mm case.
4. **Microphone.** Pick the laptop's built-in mic or a USB headset mic. Don't use a Bluetooth headset mic.
5. **Call app settings.** One screen each for Meet, Zoom and Teams: mic = `CABLE Output`, speaker = laptop speakers.
6. **Mute the laptop speakers** at the device (one-click button), not the app.
7. **During calls:** close other audio apps and turn on Do not disturb.
8. **Voices.** Pick a voice per language, with a preview.
9. **30-second sound test:**
   - The host says one sentence and sees the caption.
   - Mozhi plays a line into `CABLE Input` and checks the level.
   - Mozhi plays an English line in the headphones; the host confirms they heard it there and not from the speakers.

Target: under 10 minutes for a non-technical user.

---

## 10. Application structure

### 10.1 Process and threads

| Thread / task | Work |
| --- | --- |
| UI thread | pywebview window(s); the JS ↔ Python bridge |
| Mic capture | `sounddevice` input callback → ring buffer |
| Loopback capture | Process-loopback COM thread (MTA) → ring buffer |
| Engine (asyncio loop) | VAD, Sarvam WebSocket/HTTP calls, glossary, numbers, gating, queues |
| Playback × 2 | `sounddevice` output streams for `CABLE Input` and the headphones, fed from queues |
| Monitor | Device/endpoint notifications, the "listening to" session scan (1 Hz) |

Audio callbacks only copy frames into lock-free ring buffers; all other work happens on the engine loop, so a slow network call never causes audio glitches.

### 10.2 Proposed code layout

```
mozhi/
  app.py                 # entry point: starts engine + UI
  config.py              # settings load/save, paths
  secrets.py             # API key encrypted with Windows DPAPI
  audio/
    devices.py           # enumerate endpoints, mute/volume, same-endpoint, BT hands-free detection
    process_loopback.py  # VAD\Process_Loopback capture (COM)
    mic.py               # real-mic capture
    playback.py          # output streams for CABLE Input and headphones
    sessions.py          # session scan ("listening to"), session ducking
    resample.py
  engine/
    vad.py               # Silero ONNX wrapper + segmenter
    pipeline.py          # one direction: segment → recognise → translate → speak
    routing.py           # language-pair → steps (section 4.1)
    gating.py            # echo gate, English queue, pause
    session.py           # a call: both pipelines, transcript, metrics
  sarvam/
    client.py            # STT stream, STT-translate, Translate, TTS stream, LLM
  features/
    glossary.py
    numbers.py           # extraction, normalisation, cross-check
    summary.py           # SummaryProvider + Sarvam implementation
    cues.py              # translating tone, consent line cache
  storage/
    calls.py             # transcripts, summaries, call history
  ui/
    web/                 # HTML/CSS/JS, bundled fonts and icons (no CDN)
    bridge.py            # Python API exposed to JS; event push to JS
tools/
  routing_tests.py       # tests A–D
tests/                   # unit tests (glossary, numbers, routing table, gating)
```

### 10.3 UI

- **pywebview** with the Edge WebView2 runtime (built into Windows 11; the installer adds it on Windows 10 if missing).
- Two windows:
  - **Main window, 1280 × 800:** Setup, Before the call, After the call, History, Settings.
  - **Compact live-call window, 380 × 640:** stays on top of the call app. The main window hides during a call.
- The front end is plain HTML, CSS and JS, built from the design system in `stitch_mozhi_live_voice_translator/`: ink and parchment colours, Anek, Inter and JetBrains Mono. Fonts and icons are **bundled locally**, not loaded from a CDN. The mockups are a visual reference; behaviour follows the PRD.
- **Bridge:**
  - JS calls Python through `window.pywebview.api` (start call, pause, end, save settings, copy summary).
  - Python pushes events to JS (`caption`, `status`, `readback`, `listening_to`, `warning`) through `evaluate_js`.
- **Screens beyond the mockups**, designed in the same style:
  - API key entry
  - Pre-call check results
  - Headphone, wired and Bluetooth-mic warnings
  - Offline / pass-through banner
  - "Listening to…" line
  - "Catching up…" state
  - Call history list

**Built in Phase 4** (`mozhi/ui/`): `bridge.py` (the `Api` methods JS calls, an event pump thread that pushes events with `evaluate_js` so the engine never waits on the UI, and a caption mapper that turns pipeline events into one caption per turn), `soundtest.py` (voice preview, mic, call line, headphones tests), and `web/` (tokens, components, the main window and the live window). Design tokens follow DESIGN.md; fonts are bundled woff2 subsets (Latin, Tamil, Devanagari). The API key never goes to the page, only a masked form. Pages open in a normal browser with `?dev` and sample data, for design checks.

**Screens and the requirements they cover**

| Screen | Covers |
| --- | --- |
| Setup (first run) | F8, F19 (API key), F14 (default voices) |
| Before the call | F6 language pickers, F10 per-call glossary, F20 pre-call check |
| Live call (compact) | F7 captions, F9 pause, F11 read-back card, F13 status, F21 offline banner, "Listening to…" |
| After the call | F12 summary (language toggle, Copy for WhatsApp, Save transcript) |
| History | F23 past calls |
| Settings | F14 voices, F10 saved glossary, devices, F24 dark mode, privacy, API key |

---

## 11. Storage, privacy and security

All data stays on the laptop, under `%APPDATA%\Mozhi\`:

```
settings.json          # languages, devices, voices, toggles (no secrets)
secrets.bin            # Sarvam key, encrypted with Windows DPAPI (current user)
glossary.json          # saved glossary
calls/
  2026-12-24_1030/
    call.json          # the call as data: turns, numbers, read-backs, flags, cost
    transcript.md      # readable copy, rewritten at the end with flags and read-backs
    summary.json       # structured summary (after the call)
    metrics.json       # per-turn timings and counts, no audio
logs/
  mozhi.log            # rotating; never contains audio or the API key
```

- **No audio is ever written to disk.** Audio lives only in memory buffers and is sent to Sarvam for processing.
- The API key never appears in settings, logs, or anything shared.
- Transcripts and summaries are saved only on the host's laptop (PRD privacy requirement). "Save transcript" lets the host export a copy wherever they choose.
- The other side is told by the consent line (6.4).
- **History** lists the call folders newest first. Calls from before Phase 5, which have no `call.json`, are read from `metrics.json`. **Delete call** removes the folder (not while that call is running). Call ids are checked against `YYYY-MM-DD_HHMM`, so the UI can never name a path outside `calls\`.

---

## 12. Metrics and logging

To measure the PRD's success metrics, each call writes `metrics.json`:

| PRD metric | Source |
| --- | --- |
| Turn delay < 3 s for 90% of turns | Per-turn timestamps (4.4) |
| Number accuracy 95%+ | Number check flags + host's Correct/Repeat clicks |
| Host-noticed error rate < 1 in 10 | A "flag this turn" action on each caption |
| Summary shared 60%+ | Copy-button clicks |
| Cost per 5-minute call < ₹25 | STT seconds and TTS/Translate characters counted per call, multiplied by Sarvam's price list |

Listener-understood and comfort scores come from the post-call form, outside the app.

**Cost guard (PRD risk), built:**
- **Limits:** Settings has an optional per-call and per-month limit in ₹. The month total is the sum of `cost_inr` in this month's `call.json` files, summaries included.
- **Live window:** shows the call's running cost.
- **At 80%:** an info warning.
- **At the limit:** a blocking warning, and both directions switch to pass-through: the two people hear each other directly and nothing goes to Sarvam. **Keep translating** lifts the limit for the rest of that call.
- **Rates:** STT ₹30/hour, Translate ₹20 per 10K characters, TTS ₹20 per 10K characters, LLM ₹10/₹25 per 1M tokens.

---

## 13. Packaging and install

**Changed in Phase 6: a script installer, not PyInstaller + Inno Setup.** The PyInstaller build worked, but Windows 11's **Smart App Control** (on by default on new installs, and enforced on this laptop) blocked the unsigned `Mozhi.exe` ("An Application Control policy has blocked this file"; CodeIntegrity events 3033/3077). An unsigned Inno `setup.exe` would be blocked the same way. A code-signing certificate costs more than this project's whole budget, and asking users to turn Smart App Control off is not an option: it can't be turned back on without reinstalling Windows. Software Windows already trusts does run: python.org's `python.exe`/`pythonw.exe` are signed by the Python Software Foundation, and the pip wheels' DLLs load.

So `packaging/install.ps1` builds the app from signed and hash-pinned parts:

| Step | What |
| --- | --- |
| 1 | Checks Windows 10 2004+ (build 19041), 64-bit |
| 2 | Uses the release folder it sits in, or downloads `Mozhi-<v>.zip` from the GitHub release and checks its SHA-256 |
| 3 | Closes a running Mozhi (upgrade in place) |
| 4 | Python 3.12.10 **embeddable** zip from python.org: SHA-256 pinned, and `python.exe` must carry a valid Authenticode signature from the Python Software Foundation |
| 5 | pip 26.3.1 wheel, SHA-256 pinned, unpacked into `site-packages` |
| 6 | `pip install --require-hashes --only-binary :all:` from `requirements-lock.txt` (26 packages, every one hash-pinned). `proxy_tools` has no wheel on PyPI, so a locally built wheel ships in `vendor/` |
| 7 | Copies the app, precompiles it, and checks it imports and reports the expected version |
| 8 | WebView2: checks the registry; if missing, downloads Microsoft's bootstrapper and checks its Microsoft signature |
| 9 | Start menu and desktop shortcuts (`pythonw.exe -m mozhi`, Mozhi icon), and an entry in Installed apps with an uninstaller |
| 10 | Points to VB-CABLE if it isn't installed (not bundled: its licence and driver install are VB-Audio's) |

- Installs per user to `%LOCALAPPDATA%\Programs\Mozhi` (about 290 MB), with no admin rights. The `._pth` file isolates the embedded Python from any other Python on the PC.
- `packaging/uninstall.ps1` stops Mozhi, puts back Windows' default devices if a call left them switched, removes the shortcuts, the Installed-apps entry and the install folder, and asks before deleting the user's calls and settings in `%APPDATA%\Mozhi` (kept by default).
- The installed app ignores the developer `.env`; the API key comes only from the encrypted `secrets.bin`. With no console, logging goes only to the log file.
- `tools/build_release.py` builds `build/release/Mozhi-<v>.zip` from git-tracked files only, plus a standalone `install.ps1` with the zip's URL and hash filled in, and `SHA256SUMS.txt`. `--relock` refreshes the lock file.
- Still true: no PyTorch (Silero runs on onnxruntime); fonts and the VAD model ship with the app.

**Test results (21 Dec 2026, this laptop, Smart App Control enforced):**

| Test | Result |
| --- | --- |
| Fresh install from nothing (download Python, pip, 26 packages) | 34 s, exit 0 |
| Installed app launched from its shortcut | Window opened and the pre-call check ran; **zero** CodeIntegrity blocks |
| Native parts inside the installed Python | Silero VAD loads (onnxruntime 1.32.0), 18 output devices, COM endpoints, soxr, pythonnet + WebView2 |
| Upgrade in place, downloading the release zip | Passed |
| Tampered zip hash | Refused; the existing install kept working |
| Quiet uninstall | Folder, shortcuts and Installed-apps entry removed; all 14 data files kept |

Not yet done: the clean-machine test (second laptop or new Windows account), which also times setup.

---

## 14. Testing strategy

| Level | What |
| --- | --- |
| Routing tests (A–D) | `tools/routing_tests.py`. Rerun with real Meet audio and with Bluetooth, USB and wired headphones. |
| Unit tests | Language routing table; glossary placeholders round-trip; number extraction and normalisation in en/ta/hi; gating rules and queue cap; summary JSON parsing |
| Pipeline tests | Pre-recorded clips (English, Tamil, Hindi, code-mixed, number-heavy) played through the pipeline offline. Check transcript, translation numbers and latency. |
| Call-app matrix | Meet (Chrome, Edge), Zoom, Teams × Bluetooth / USB / wired headphones |
| Failure tests | Pull the network mid-call; unplug headphones; unmute speakers; start Spotify mid-call |
| Field tests | 5 real calls with supervisors and vendors (PRD release step 6) |

---

## 15. Build phases

Follows the PRD release plan, adjusted for the decisions above. Each phase ends with its exit check.

| Phase | Work | Requirements | Exit check |
| --- | --- | --- | --- |
| 1. Routing proof | Process loopback, device helpers, tests A–D with real Meet and headphones | F1, F3 capture, F4 | A, C, D pass with real Meet |
| 2. Outgoing | Mic → VAD → STT → Translate → TTS → CABLE Input; minimal debug window | F1, F2, F5, F6 | Friend hears understandable Tamil within 3 s |
| 3. Incoming | Loopback → VAD → STT-translate → TTS → headphones; gating and queue; captions | F3, F5, F7 | 5-minute two-way call on Meet |
| 4. All language pairs, apps, core UI | Routing table for all 6 directions; Zoom/Teams; setup guide; pre-call check; pause; status cue; offline pass-through; API key | F6, F8, F9, F13, F15, F19, F20, F21 | Setup under 10 min; failure tests pass |
| 5. P1 features | Glossary, number read-back, summary, voice choice, consent line, history, dark mode | F10–F12, F14, F22–F24 | Number accuracy ≥ 95% on test clips |
| 6. Package and field test | Installer; 5 real calls; metrics; fixes; demo video | All | 5 of 5 calls completed without a translator |

---

## 16. Open items and risks

| Item | Plan |
| --- | --- |
| Exact Sarvam endpoints, language codes, voice IDs and streaming behaviour | Confirm once the API key exists; isolated in `mozhi/sarvam/` |
| Whether STT-translate also returns the original-language text | Resolved: it doesn't (final is English only). The parallel caption-only STT call is built (4.1) |
| WhatsApp Desktop | Set aside: process loopback cannot capture its call audio (3.6). Endpoint loopback of the laptop speakers works and is the route if it returns |
| Zoom or Teams may bypass process loopback like WhatsApp | Checked in Phase 4 with the session meter vs capture comparison; fall back to endpoint loopback of the laptop speakers (3.6) |
| Exclude-mode loopback picks up other apps | Setup guidance + "Listening to" line now; include mode later |
| Wired-jack users hear faint original audio | Accepted with a clear warning; recommend Bluetooth/USB |
| Bluetooth headphone latency adds ~150–250 ms to what the host hears | Within budget; noted in the setup guide |
| Some audio drivers behave differently with endpoint mute | Test B shows volume 0 works as a fallback; the pre-call check can use it if mute fails |
| Voice catalogue | Resolved for now: no female Tamil voice exists, so female voices made for English, Hindi and Telugu are offered for Tamil (§6.5). Recheck when Sarvam adds Tamil voices |
| Echo-gate threshold (0.55) | Set from synthetic tests; tune in a live speakerphone call |
| Summary quality on real calls | 12 of 12 on 3 written test transcripts (§6.6); real calls are messier. Numbers and dates are checked in code, and the host can Try again. Recheck on the Phase 6 field calls |
| Hindi → Tamil drops a code-like term at the end of a sentence ("SKU 4471", 1 in 3) | Flagged on screen by the glossary and number checks; not fixable on Mozhi's side |
| Headphones reconnecting mid-call | A new stream is opened from PortAudio's cached device list; may fail for a Bluetooth device that changed index (then: end and restart the call). Test in Phase 4 failure tests |

---

## 17. Later (v2 and beyond)

- **macOS** (BlackHole + an equivalent of process loopback).
- **Include-mode loopback** on the call app only.
- English ↔ **Mandarin** with a second speech provider behind the same `sarvam/`-style interface.
- Simultaneous mode, own-voice option, Chrome extension, team glossaries, as in the PRD.
