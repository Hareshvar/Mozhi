# Mozhi field-test kit (Phase 6)

Everything needed for the five field calls: how to set up, what to ask both sides afterwards, and how to turn the calls into the PRD metrics.

---

## 1. Before the first call: clean-machine test

Do this once, on a second Windows laptop or a new Windows user account. It is also how the PRD's setup-time target (under 10 minutes) is measured.

1. Start a timer.
2. Run `install.ps1` from the release (right-click → **Run with PowerShell**).
3. Install VB-CABLE if the installer says it's missing, then restart.
4. Open Mozhi from the Start menu, paste the Sarvam key, and follow the setup guide to the end.
5. Stop the timer at the sound test's last green tick. Write the minutes down as `setup_minutes` for the first call.

Note anything that confused you. Each note is a candidate for "Fix the top issues".

---

## 2. Before each call (host)

- [ ] Headphones connected (AirPods or wired). Not the laptop speakers.
- [ ] Mozhi open. In the pre-call check every row is green, or you know why one isn't.
- [ ] You speak / They speak set correctly. For a Hindi call, set "They speak" to Hindi.
- [ ] Glossary has the names, sites and product terms likely to come up.
- [ ] In Meet / Zoom / Teams, mic and speaker set as the setup guide showed.
- [ ] Use Mozhi's **Pause** to stop translating, not the call app's mute. With the call app muted, they don't hear the translation either.
- [ ] Have a few numbers ready to say: a quantity, a price, a date. Number accuracy needs them.
- [ ] Flag any turn that came out wrong (**Flag this turn** on its caption) during or right after the call.

After the call:

- [ ] Open the summary. If it's useful, **Copy for WhatsApp** and send it to them. Shared summaries are a metric.
- [ ] Ask them the three questions below, by phone or WhatsApp, in their language.
- [ ] Fill in your own row of the form.

---

## 3. Post-call form: the other person

Ask after the call, in their language. Note the answers in English in `forms.csv` (§5).

### Tamil

1. என் பேச்சில் உங்களுக்கு எவ்வளவு புரிந்தது?
   முழுவதும் (100) · பெரும்பாலும் (75) · பாதி (50) · கொஞ்சம் (25) · எதுவும் இல்லை (0)
2. இந்த மொழிபெயர்ப்புடன் பேசுவது எவ்வளவு வசதியாக இருந்தது? 1 (வசதியில்லை) முதல் 5 (மிக வசதி) வரை சொல்லுங்கள்.
3. வேறு ஏதாவது சொல்ல விரும்புகிறீர்களா? (குரல், தாமதம், தவறான சொற்கள்)

### Hindi

1. मेरी बातों में से आपको कितना समझ आया?
   पूरा (100) · ज़्यादातर (75) · आधा (50) · थोड़ा (25) · कुछ नहीं (0)
2. इस अनुवाद के साथ बात करना कितना आसान लगा? 1 (बिल्कुल नहीं) से 5 (बहुत आसान) तक बताइए।
3. और कुछ कहना चाहेंगे? (आवाज़, देरी, गलत शब्द)

### English (for reference)

1. How much of what I said did you understand? All (100) · Most (75) · Half (50) · A little (25) · None (0)
2. How comfortable was talking through the translation, from 1 (not at all) to 5 (very)?
3. Anything else? (voice, delay, wrong words)

---

## 4. Post-call form: you (the host)

1. **Did you need a human translator, or have to switch language, to finish the call?** yes / no
2. **How many numbers, prices or dates came out wrong?** Read the transcript in History. Count every one that was said and translated differently, or that the other person got wrong.
3. **Setup minutes**, only for the clean-machine run (§1).
4. Notes: what went wrong, what they said, what to fix first.

---

## 5. Recording the answers

Copy [tools/forms-template.csv](tools/forms-template.csv) to `forms.csv`, outside the repo (it holds partner feedback). One row for you and one for the other person per call:

| Column | Who | Value |
| --- | --- | --- |
| `call_id` | both | The call's folder name in `%APPDATA%\Mozhi\calls`, e.g. `2026-12-28_1030` |
| `role` | both | `host` or `other` |
| `understood_pct` | other | 0–100 |
| `comfort` | other | 1–5 |
| `needed_translator` | host | `yes` or `no` |
| `numbers_wrong` | host | a count |
| `setup_minutes` | host | minutes, or blank |
| `notes` | both | free text |

---

## 6. The report

```powershell
python tools/field_report.py --since 2026-12-28 --forms C:\path\to\forms.csv --out field-report.md
python tools/field_report.py 2026-12-28_1030 2026-12-29_1600 --forms C:\path\to\forms.csv
```

The report has one row per call, then the PRD metrics with ✓, ✗ or *needs data*:

| Metric | Target | Comes from |
| --- | --- | --- |
| Calls completed without a human translator | 5 of 5 | host form |
| Turn delay under 3 s | 90%+ of turns | `metrics.json` |
| Number and date accuracy | 95%+ | host form; Mozhi's own check if a form is missing |
| Listener understood | 80%+ | other side's form |
| Host-noticed errors | under 1 in 10 turns | flagged turns |
| Setup time | under 10 min | clean-machine run |
| Other side's comfort | 4+ average | other side's form |
| Summary shared | 60%+ of calls | Copy for WhatsApp was used |
| Cost per 5-minute call | under ₹25 | the call's cost |

Run it from the repo with the dev venv. It reads the installed app's calls from `%APPDATA%\Mozhi`. The report quotes no transcript text, but keep `forms.csv` and the report out of git unless the partners agree.

---

## 7. Plan for the five calls

| # | Language | App | Who |
| --- | --- | --- | --- |
| 1 | Tamil | Meet | |
| 2 | Tamil | Meet | |
| 3 | Hindi | Meet | |
| 4 | Tamil or Hindi | Zoom | |
| 5 | Tamil or Hindi | Teams or Meet | |

Aim for 5 minutes or more each, with real work talk (quantities, dates, sites). The budget is ₹150–200 including retests. Mozhi warns at 80% of the per-call limit set in Settings.

The demo video (60–90 s, split screen of both sides) can be recorded on one of these calls if the partner agrees, or on a friend call afterwards.
