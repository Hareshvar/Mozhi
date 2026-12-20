# Mozhi

Live two-way voice translation for desktop calls between English, Tamil and Hindi. Only the host installs it; the other person joins Meet, Zoom, Teams or WhatsApp Desktop as usual.

- What it does: [Mozhi_PRD.md](Mozhi_PRD.md)
- How it's built: [Architecture.md](Architecture.md)
- Build plan: [Implementation.md](Implementation.md)

**Status:** Phase 0 (project setup). The app opens an empty window; translation arrives in later phases.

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
  audio/            devices, process loopback (Phase 1 spike code kept here)
  engine/           VAD, pipelines, routing, gating, call session
  sarvam/           Sarvam client
  features/         glossary, numbers, summary, cues
  storage/          transcripts and call history
  ui/               bridge.py and web/ (HTML/CSS/JS, fonts bundled locally)
tools/
  routing_tests.py  audio routing tests A–D
  tone_source.py    stand-in "call app" for the routing tests
tests/              unit tests
```

## Routing tests (Phase 1)

```powershell
python tools\routing_tests.py --list
python tools\routing_tests.py --speaker "Realtek" --c "<headphones name>"
```

Results are written as JSON to `logs/` in the repo (ignored by git).
