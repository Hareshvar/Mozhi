"""Number accuracy on the Phase 5 test set (Implementation.md, F11).

    python tools/number_accuracy.py          # extraction and normalisation, offline
    python tools/number_accuracy.py --live   # also translate every sentence with Sarvam
                                             # into the other two languages and cross-check

Offline: for each sentence, the values Mozhi finds are compared with the
expected ones. Accuracy = values found correctly / values expected; extra
values found are reported too.

Live (about ₹15 of Translate): every sentence goes through Sarvam Translate
(mayura:v1, modern-colloquial, the same as calls) into the other two languages,
after numbers said in words are written as digits, as calls do (--raw skips that).
For each translation it counts how many sentences the cross-check passes
(numbers survived) and lists the ones it flags, so a person can judge whether
the flag is a real translation error or a false alarm.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mozhi.features.numbers import cross_check, digits_for_translation, extract  # noqa: E402

SET_PATH = ROOT / "tests" / "data" / "number_set.json"


def load_set(path: Path = SET_PATH) -> tuple[date, list[dict]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return date.fromisoformat(data["today"]), data["sentences"]


def score(path: Path = SET_PATH) -> dict:
    today, sentences = load_set(path)
    expected = correct = extra = 0
    failures = []
    for s in sentences:
        found = Counter(v.display for v in extract(s["text"], s["lang"], today))
        want = Counter(s["expect"])
        hit = sum((found & want).values())
        expected += sum(want.values())
        correct += hit
        extra += sum((found - want).values())
        if found != want:
            failures.append(
                {
                    "lang": s["lang"],
                    "text": s["text"],
                    "expected": s["expect"],
                    "found": list(found.elements()),
                }
            )
    return {
        "sentences": len(sentences),
        "values_expected": expected,
        "values_correct": correct,
        "values_extra": extra,
        "accuracy": correct / expected if expected else 0.0,
        "failures": failures,
    }


async def live(today: date, sentences: list[dict], digits: bool = True) -> dict:
    from mozhi import env
    from mozhi.sarvam.client import SarvamClient

    env.load_env()
    key = os.environ.get("SARVAM_API_KEY")
    if not key:
        raise SystemExit("SARVAM_API_KEY not set (.env)")
    results = {"checked": 0, "passed": 0, "flagged": []}
    async with SarvamClient(key) as client:
        for s in sentences:
            src_vals = extract(s["text"], s["lang"], today)
            for tgt in ("en", "ta", "hi"):
                if tgt == s["lang"]:
                    continue
                sent = digits_for_translation(s["text"], s["lang"], today) if digits else s["text"]
                out = await client.translate(sent, s["lang"], tgt)
                mismatch = cross_check(src_vals, extract(out, tgt, today))
                results["checked"] += 1
                if mismatch:
                    results["flagged"].append(
                        {
                            "from": s["lang"],
                            "to": tgt,
                            "text": s["text"],
                            "translation": out,
                            "mismatch": mismatch,
                        }
                    )
                else:
                    results["passed"] += 1
        results["usage"] = client.usage.as_dict()
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="translate with Sarvam and cross-check")
    parser.add_argument(
        "--raw", action="store_true", help="--live without writing number words as digits first"
    )
    parser.add_argument("--json", type=Path, help="write the full results here")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    result = score()
    print(
        f"Extraction: {result['values_correct']}/{result['values_expected']} values "
        f"({result['accuracy']:.1%}) on {result['sentences']} sentences; {result['values_extra']} extra"
    )
    for f in result["failures"]:
        print(
            f"  [{f['lang']}] {f['text']}\n     expected {f['expected']}\n     found    {f['found']}"
        )
    if args.live:
        today, sentences = load_set()
        lv = asyncio.run(live(today, sentences, digits=not args.raw))
        result["live"] = lv
        print(
            f"\nLive cross-check: {lv['passed']}/{lv['checked']} translations passed; cost {lv['usage']}"
        )
        for f in lv["flagged"]:
            print(
                f"  {f['from']}->{f['to']}: {f['text']}\n     -> {f['translation']}\n     {f['mismatch']}"
            )
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
