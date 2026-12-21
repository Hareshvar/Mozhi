"""Score the after-call summary on the test transcripts (Implementation.md Phase 5).

    python tools/summary_accuracy.py            # each call once
    python tools/summary_accuracy.py --runs 4   # each call 4 times (LLM output varies)

Uses Sarvam (about ₹0.02 per summary). A run passes when every expected number
and [owner, due date] pair is in the summary, no forbidden phrase is, and every
field is in the right language. Results: tests/data/summary_calls.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi.features import summary as sm  # noqa: E402
from mozhi.features.numbers import extract, same  # noqa: E402

DATA = ROOT / "tests" / "data" / "summary_calls.json"


def score(call: dict, s: dict) -> dict:
    day = date.fromisoformat(call["started"][:10])
    got = [v for n in s["numbers"] for v in extract(n["value"], "en", day)]
    want = [w for e in call["expect"]["numbers"] for w in extract(e, "en", day)]
    nums = sum(any(same(w, g) for g in got) for w in want)
    acts = sum(
        any(a["owner"] == owner and (not due or a["due"] == due) for a in s["action_items"])
        for owner, due in call["expect"]["actions"]
    )
    text = sm.whatsapp_text(s, call)
    bad = [m for m in call["must_not"] if m in text]
    wrong = sm.fix_languages(json.loads(json.dumps(s)), call["you_speak"], call["they_speak"])
    ok = nums == len(want) and acts == len(call["expect"]["actions"]) and not bad and not wrong
    return {"numbers": f"{nums}/{len(want)}", "actions": f"{acts}/{len(call['expect']['actions'])}",
            "must_not": bad, "wrong_language": wrong, "ok": ok}  # fmt: skip


async def run(runs: int) -> int:
    from mozhi import env
    from mozhi.sarvam.client import SarvamClient

    env.load_env()
    key = os.environ.get("SARVAM_API_KEY")
    if not key:
        raise SystemExit("SARVAM_API_KEY not set (.env)")
    calls = json.loads(DATA.read_text(encoding="utf-8"))["calls"]
    passed = total = 0
    async with SarvamClient(key) as client:
        for rep in range(runs):
            for call in calls:
                try:
                    r = score(call, await sm.summarize_call(sm.SarvamSummary(client), call))
                except sm.SummaryError as exc:
                    r = {"ok": False, "error": str(exc)}
                total += 1
                passed += r["ok"]
                print(rep + 1, call["id"], r, flush=True)
        print(f"passed {passed}/{total}, cost ₹{client.usage.cost_inr():.2f}")
    return 0 if passed == total else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    return asyncio.run(run(parser.parse_args().runs))


if __name__ == "__main__":
    sys.exit(main())
