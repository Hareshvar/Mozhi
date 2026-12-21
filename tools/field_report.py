"""Score field calls against the PRD success metrics (Implementation.md Phase 6).

    python tools/field_report.py 2026-12-28_1030 2026-12-28_1415 ... --forms forms.csv
    python tools/field_report.py --since 2026-12-28 --forms forms.csv --out report.md

Reads each call's call.json and metrics.json from %APPDATA%\\Mozhi\\calls, plus
the post-call form answers (Field-test-kit.md), and prints a Markdown report:
one row per call, then each PRD metric against its target.

forms.csv columns (one row per person per call):
    call_id, role, understood_pct, comfort, needed_translator, numbers_wrong, setup_minutes, notes
role is "host" or "other". The host's row gives needed_translator (yes/no),
numbers_wrong (how many numbers were wrong on the call, from the host's own
check against the transcript) and, once, setup_minutes. The other person's row
gives understood_pct (0-100) and comfort (1-5).
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi import config  # noqa: E402
from mozhi.storage.calls import call_dir, list_calls, load_call  # noqa: E402

TARGETS = {
    "completed": ("Calls completed without a human translator", "5 of 5"),
    "delay": ("Turn delay under 3 s", "90%+ of turns"),
    "numbers": ("Number and date accuracy", "95%+"),
    "understood": ("Listener understood", "80%+ of turns"),
    "errors": ("Host-noticed errors (flagged turns)", "under 1 in 10"),
    "setup": ("Setup time", "under 10 min"),
    "comfort": ("Other side's comfort", "4+ average"),
    "shared": ("Summary shared", "60%+ of calls"),
    "cost": ("Cost per 5-minute call", "under ₹25"),
}


def _yes(value: str) -> bool | None:
    v = (value or "").strip().lower()
    return (
        True
        if v in ("yes", "y", "true", "1")
        else False
        if v in ("no", "n", "false", "0")
        else None
    )


def _num(value: str) -> float | None:
    try:
        return float(str(value).strip().rstrip("%"))
    except ValueError:
        return None


def _significant(v: dict) -> bool:
    """The values Mozhi cross-checks (numbers.significant, from the saved dict)."""
    if v.get("kind") in ("money", "percent", "date", "time"):
        return True
    try:
        return float(v.get("value")) >= 10
    except (TypeError, ValueError):
        return False


def load_forms(path: Path | None) -> dict[str, dict[str, list[dict]]]:
    forms: dict[str, dict[str, list[dict]]] = {}
    if path is None:
        return forms
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            cid = (row.get("call_id") or "").strip()
            role = (row.get("role") or "").strip().lower()
            if cid and role in ("host", "other"):
                forms.setdefault(cid, {}).setdefault(role, []).append(row)
    return forms


def call_stats(call: dict, metrics: dict, form: dict[str, list[dict]]) -> dict:
    turns = [t for t in call.get("turns", []) if not t.get("announcement")]
    sides = [metrics.get(s, {}).get("summary", {}) for s in ("outgoing", "incoming")]
    voiced = sum(s.get("voiced_turns", 0) for s in sides)
    within = sum(s.get("within_3s", 0) for s in sides)
    delays = [
        t["delay_ms"]
        for s in ("outgoing", "incoming")
        for t in metrics.get(s, {}).get("turns", [])
        if t.get("delay_ms") is not None
    ]
    # Numbers: every significant value said, and how many the translation changed.
    said = sum(
        1 for t in turns for v in (t.get("numbers") or {}).get("source", []) if _significant(v)
    )
    changed = sum(len((t.get("numbers") or {}).get("mismatch", [])) for t in turns)
    host = (form.get("host") or [{}])[0]
    others = form.get("other") or []
    wrong = _num(host.get("numbers_wrong", ""))
    minutes = call.get("minutes") or 0.0
    cost = call.get("cost_inr") or (metrics.get("usage") or {}).get("cost_inr", 0.0)
    understood = [u for r in others if (u := _num(r.get("understood_pct", ""))) is not None]
    comfort = [c for r in others if (c := _num(r.get("comfort", ""))) is not None]
    return {
        "id": call["id"],
        "pair": f"{call.get('you_speak', '?')}↔{call.get('they_speak', '?')}",
        "minutes": minutes,
        "turns": len(turns),
        "voiced": voiced,
        "within_3s": within,
        "median_delay_s": statistics.median(delays) / 1000 if delays else None,
        "numbers_said": said,
        "numbers_changed": changed,
        "numbers_wrong_host": wrong,
        "flagged": sum(1 for t in turns if t.get("flagged")),
        "readback": metrics.get("readback") or {},
        "intro_played": bool(metrics.get("intro_played")),
        "shared": (call.get("copied") or 0) > 0,
        "cost": cost,
        "cost_5min": cost / minutes * 5 if minutes else None,
        "completed": _yes(host.get("needed_translator", "")) is False
        if host.get("needed_translator")
        else None,
        "understood": statistics.mean(understood) if understood else None,
        "comfort": statistics.mean(comfort) if comfort else None,
        "setup_minutes": _num(host.get("setup_minutes", "")),
    }


def _pct(n: float, d: float) -> str:
    return f"{100 * n / d:.0f}%" if d else "–"


def report(rows: list[dict]) -> str:
    out = ["# Mozhi field calls", ""]
    out += [
        "| Call | Pair | Min | Turns | ≤ 3 s | Median delay | Numbers (said / changed) | Flagged | Read-back (✓ / not) | Intro | Shared | Cost | Understood | Comfort |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        rb = r["readback"]
        delay = f"{r['median_delay_s']:.1f} s" if r["median_delay_s"] is not None else "–"
        understood = f"{r['understood']:.0f}%" if r["understood"] is not None else "–"
        comfort = f"{r['comfort']:.1f}" if r["comfort"] is not None else "–"
        cells = [
            r["id"], r["pair"], f"{r['minutes']:.1f}", r["turns"], _pct(r["within_3s"], r["voiced"]),
            delay, f"{r['numbers_said']} / {r['numbers_changed']}", r["flagged"],
            f"{rb.get('confirmed', 0)} / {rb.get('not_confirmed', 0)}",
            "yes" if r["intro_played"] else "no", "yes" if r["shared"] else "no",
            f"₹{r['cost']:.1f}", understood, comfort,
        ]  # fmt: skip
        out.append("| " + " | ".join(str(c) for c in cells) + " |")
    out += [
        "",
        "## Against the PRD success metrics",
        "",
        "| Metric | Target | Result | Met? |",
        "| --- | --- | --- | --- |",
    ]

    def line(key: str, result: str, met: bool | None) -> None:
        name, target = TARGETS[key]
        out.append(
            f"| {name} | {target} | {result} | {'✓' if met else '✗' if met is False else 'needs data'} |"
        )

    n = len(rows)
    done = [r["completed"] for r in rows if r["completed"] is not None]
    line("completed", f"{sum(done)} of {len(done)} with a host form" if done else "no host forms",
         (sum(done) == n and n >= 5) if len(done) == n and n else None)  # fmt: skip
    voiced, within = sum(r["voiced"] for r in rows), sum(r["within_3s"] for r in rows)
    line(
        "delay",
        f"{_pct(within, voiced)} of {voiced} turns",
        within >= 0.9 * voiced if voiced else None,
    )
    said = sum(r["numbers_said"] for r in rows)
    wrong_host = [r["numbers_wrong_host"] for r in rows if r["numbers_wrong_host"] is not None]
    wrong = sum(wrong_host) if wrong_host else sum(r["numbers_changed"] for r in rows)
    source = "host's check" if len(wrong_host) == n and n else "Mozhi's cross-check only"
    line("numbers", f"{_pct(said - wrong, said)} of {said} values ({source})",
         (said - wrong) >= 0.95 * said if said else None)  # fmt: skip
    und = [r["understood"] for r in rows if r["understood"] is not None]
    line("understood", f"{statistics.mean(und):.0f}% average" if und else "no forms",
         statistics.mean(und) >= 80 if und else None)  # fmt: skip
    turns, flagged = sum(r["turns"] for r in rows), sum(r["flagged"] for r in rows)
    line(
        "errors",
        f"{flagged} of {turns} turns ({_pct(flagged, turns)})",
        flagged < 0.1 * turns if turns else None,
    )
    setup = [r["setup_minutes"] for r in rows if r["setup_minutes"] is not None]
    line("setup", f"{max(setup):.0f} min (longest)" if setup else "not recorded",
         max(setup) < 10 if setup else None)  # fmt: skip
    com = [r["comfort"] for r in rows if r["comfort"] is not None]
    line("comfort", f"{statistics.mean(com):.1f} average" if com else "no forms",
         statistics.mean(com) >= 4 if com else None)  # fmt: skip
    shared = sum(r["shared"] for r in rows)
    line("shared", f"{shared} of {n} calls" if n else "–", shared >= 0.6 * n if n else None)
    costs = [r["cost_5min"] for r in rows if r["cost_5min"] is not None]
    line("cost", f"₹{statistics.mean(costs):.1f} average (₹{max(costs):.1f} highest)" if costs else "–",
         max(costs) < 25 if costs else None)  # fmt: skip
    out += ["", "Numbers: *changed* is what Mozhi's own check caught (said one number, translated another). "
            "The host's count of wrong numbers, from the form, is used when every call has one."]  # fmt: skip
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("calls", nargs="*", help="call ids (folder names in the calls folder)")
    p.add_argument("--since", help="every call from this date on (YYYY-MM-DD)")
    p.add_argument("--forms", type=Path, help="post-call form answers (CSV)")
    p.add_argument("--root", type=Path, help="calls folder (default: %%APPDATA%%\\Mozhi\\calls)")
    p.add_argument("--out", type=Path, help="write the report here as well")
    a = p.parse_args(argv)
    root = a.root or config.calls_dir()
    ids = list(a.calls)
    if a.since:
        ids += [c["id"] for c in list_calls(root) if c["id"] >= a.since and c["id"] not in ids]
    if not ids:
        p.error("name the calls, or use --since")
    forms = load_forms(a.forms)
    rows = []
    for cid in sorted(ids):
        call, path = load_call(cid, root), call_dir(cid, root)
        if call is None or path is None:
            print(f"skipped {cid}: not found in {root}", file=sys.stderr)
            continue
        try:
            metrics = json.loads((path / "metrics.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metrics = {}
        rows.append(call_stats(call, metrics, forms.get(cid, {})))
    text = report(rows)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
