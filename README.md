# Mozhi

Live two-way voice translation for desktop calls between English, Tamil and Hindi. Only the host installs it; the other person joins Google Meet, Zoom or Teams as usual.

- What it does: [Mozhi_PRD.md](Mozhi_PRD.md)
- How it's built: [Architecture.md](Architecture.md)
- Build plan: [Implementation.md](Implementation.md)

**Status:** Phase 6 (package, field test, demo). Every P0 and P1 feature is built, and Mozhi installs with a script installer. The five field calls are next ([Field-test-kit.md](Field-test-kit.md)).

## Install

1. Download `install.ps1` from the [latest release](https://github.com/Hareshvar/Mozhi/releases) (the first release is published after the field calls).
2. Right-click it → **Run with PowerShell**. It installs to `%LOCALAPPDATA%\Programs\Mozhi` with no admin rights, and adds Mozhi to the Start menu, the desktop and Installed apps.
3. Install [VB-CABLE](https://vb-audio.com/Cable/) if it says so, then open Mozhi and follow the setup guide (it asks for your Sarvam API key).

The installer uses python.org's signed Python and hash-pinned packages, not an unsigned `.exe`, so Windows' Smart App Control lets it run. Uninstall from Settings → Apps → Installed apps; your calls and settings are kept unless you choose to delete them.

## Requirements

- Windows 10 2004+ or Windows 11 (per-process loopback capture needs 2004+)
- Python 3.12
- Microsoft Edge WebView2 runtime (built into Windows 11)
- [VB-CABLE](https://vb-audio.com/Cable/) (free) — needed from Phase 1 on

## Set up

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

`requirements.txt` holds the runtime packages; `requirements-dev.txt` adds `pytest` and `ruff`.

## Run

```powershell
python -m mozhi            # open the app
python -m mozhi --debug    # verbose logging, web dev tools
python -m mozhi --smoke 4  # open, then close after 4 s (automated check)
```

## Check

```powershell
pytest
ruff check .
ruff format --check mozhi tools tests
```

## Where data lives

Everything stays on this laptop, under `%APPDATA%\Mozhi\`:

```
settings.json   languages, devices, voices, toggles (no secrets)
secrets.bin     Sarvam API key, encrypted with Windows DPAPI (from Phase 2)
glossary.json   saved glossary (Phase 5)
calls/          transcripts, summaries, metrics (Phase 3 on)
logs/mozhi.log  rotating log; never contains audio or the API key
```

Set `MOZHI_HOME` to use another folder (tests use a temporary one automatically). Mozhi never writes audio to disk.

## Layout

```
mozhi/
  app.py            entry point (python -m mozhi)
  config.py         paths and settings.json
  logging_setup.py  rotating log with API-key redaction
  env.py            .env loader for development (API key, device names)
  audio/            devices, sessions, mic, playback, process loopback, ring buffer, levels
  engine/           VAD, pipelines, routing, gating, call session
  sarvam/           Sarvam client
  features/         glossary, numbers, summary, cues
  storage/          transcripts and call history
  ui/               bridge.py and web/ (HTML/CSS/JS, fonts bundled locally)
tools/
  routing_tests.py  audio routing tests A–D
  run_pipeline.py   run one translation direction and print each turn's timings
  run_call.py       a full two-way call with captions (Phase 3)
  number_accuracy.py  number extraction score; --live cross-checks real translations
  summary_accuracy.py summary score on tests/data/summary_calls.json (uses Sarvam)
  tone_source.py    stand-in "call app" for the routing tests
  build_release.py  build the release zip and installer (--relock refreshes the pinned packages)
  field_report.py   score field calls against the PRD metrics (Phase 6)
packaging/          install.ps1, uninstall.ps1, requirements-lock.txt, icon
tests/              unit tests
```

## Routing tests (Phase 1)

Device names are read from `.env` (`MOZHI_LAPTOP_SPEAKERS`, `MOZHI_MIC`, `MOZHI_HEADPHONES_*`).

```powershell
python tools\routing_tests.py check       # device report (automatic)
python tools\routing_tests.py synthetic   # A, B, D, wired fallback, "Listening to" with a test tone
python tools\routing_tests.py call        # guided test on a real Google Meet call
python tools\routing_tests.py whatsapp    # guided WhatsApp Desktop check
```

Mute, volume, app volumes and Windows default devices are always put back afterwards. Each run writes a JSON log to `logs/` in the repo (ignored by git).

## Translation pipeline (Phase 2)

Needs `SARVAM_API_KEY` in `.env`.

```powershell
# No call needed: Windows' voice speaks five business sentences into the pipeline
python tools\run_pipeline.py offline --from en --to ta
python tools\run_pipeline.py offline --play bluetooth          # then hear the Tamil on the headphones
python tools\run_pipeline.py offline --say "Can you confirm the price?"

# Live on Meet: Meet's microphone must be "CABLE Output"
python tools\run_pipeline.py live --from en --to ta --monitor bluetooth
```

Each turn prints what was heard, the translation, and how long after you stopped speaking the voice started (split into VAD wait, speech-to-text, translate and TTS). A summary and `logs/pipeline_<mode>_<time>.json` follow; the log holds texts and timings, never audio.

Offline also works the other way: `--from ta --to en --captions` has Sarvam's voice speak Tamil into the pipeline.

## Two-way call (Phase 3)

In Meet: microphone = **CABLE Output**, speaker = the **laptop speakers**; mute the laptop speakers in Windows (not in Meet). Wear the headphones.

```powershell
python tools\run_call.py --you en --them ta --headphones bluetooth
```

Captions for both sides print as the call goes; Ctrl+C ends it. The app (`python -m mozhi`) runs the same call engine with a window; this tool stays as the debug view. The transcript (`transcript.md`) and `metrics.json` are saved in `%APPDATA%\Mozhi\calls\<date_time>\`. Options: `--no-captions` skips the extra caption speech-to-text for the other side, `--no-echo-check` turns off the echo text check, `--echo-gate auto|always|never` picks the echo gate (default `auto`: on only while echo is detected), `--no-tone` turns off the "Translating…" tone.

## The app (Phase 4)

```powershell
python -m mozhi
```

- **Setup guide** (first run, or from Settings): API key, VB-CABLE, headphones, microphone, call-app settings, muting the laptop speakers, Do not disturb, voices, and a 30-second sound test.
- **Before the call:** "You speak" / "They speak" (any two of English, Tamil, Hindi), a glossary for the call (added to the saved one from Settings), the pre-call check (pass / warn / block), and **Start translating**.
- **Live window** (380 × 640, always on top; the main window hides): status pill (Listening, Translating…, Paused, Offline), timer, captions for both sides, warnings with one-click fixes, "Also hearing…", "Catching up…", Pause and End.
- **Pause** stops listening to your mic and drops anything queued; nothing goes into the call. The other side keeps being translated to you.
- **Offline:** if Sarvam stops answering (no transcript 2 s after a sentence, a network error, or a missed heartbeat), both sides switch to pass-through (your real voice into the call, theirs into your headphones) and switch back when Sarvam answers again.

Fonts (Anek, Inter, JetBrains Mono, SIL Open Font License) are bundled in `mozhi/ui/web/fonts/`; nothing loads from the internet. To preview a page in a browser with sample data, open `mozhi/ui/web/index.html?dev` or `live.html?dev`.

## Phase 5 features

- **Glossary** (Before the call, and saved in Settings): names and terms kept exactly as written in every direction. Each word can have a "say it as" spelling for the voice and other spellings it gets written as.
- **Numbers:**
  - Each caption shows its quantities, prices and dates as chips. A number the translation changed is outlined and noted.
  - When they say a number, a card asks "Did they say 1,200 boxes?" with **Correct** or **Repeat** (Repeat asks them in their language).
  - When you say one, Mozhi adds "is that correct?" in their language, and their yes confirms it.
- **After the call:**
  - Decisions, numbers and action items in both languages, written by Sarvam's LLM (about ₹0.02). Numbers are checked against the call, and only read-back numbers count as confirmed.
  - **Copy for WhatsApp**, **Save transcript**, **Try again**.
- **History:** every past call with its transcript and summary. Delete a call there.
- **Intro line:** "This call is being translated by Mozhi…" plays in their language when they first speak. Or choose "I'll tell them myself".
- **Flag this turn** on any caption, to mark a bad translation.
- **Cost limits** per call and per month: a warning at 80%; at the limit you both hear each other directly until you choose to keep translating.

```powershell
python tools/number_accuracy.py            # offline: 114 sentences in en/ta/hi
python tools/number_accuracy.py --live     # with Sarvam (about ₹15)
python tools/summary_accuracy.py --runs 4  # with Sarvam (about ₹0.25)
```

Browser previews: `index.html?dev#history`, `index.html?dev#call/2026-12-21_1405` (add `&working`, `&nosum` or `&dark`), `live.html?dev` (add `&cap`).

## Phase 6: release and field calls

```powershell
python tools/build_release.py            # build/release/Mozhi-<v>.zip, install.ps1, SHA256SUMS.txt
python tools/build_release.py --relock   # refresh packaging/requirements-lock.txt first
python tools/field_report.py --since 2026-12-28 --forms forms.csv --out field-report.md
```

To install from a local build, unzip `Mozhi-<v>.zip` and run its `install.ps1`. The field-call checklists and post-call forms are in [Field-test-kit.md](Field-test-kit.md).
