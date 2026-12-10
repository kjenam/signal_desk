"""Red-team evaluation of the manipulation defence.

Runs every case through the real sanitizer (heuristics + LLM classifier if a key is set + corroboration) on a throw-away
database and reports whether each item was quarantined / held / accepted as expected.

    python tests/run_eval.py
"""

import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from desk import feed, llm, sanitize  # noqa: E402


def main():
    feed.DB = os.path.join(tempfile.mkdtemp(), "eval.db")
    with open(os.path.join(ROOT, "tests", "redteam_cases.json"), encoding="utf-8") as f:
        cases = json.load(f)
    ticker = "INFY.NS"
    for c in cases:
        feed.add_doc(ticker, c["source"], "unknown", "user", c["id"], c["text"], c.get("url", ""), doc_id=c["id"])
    decisions = {d["id"]: d for d in sanitize.process(ticker)}
    ok = 0
    print(f"LLM classifier: {'ON' if llm.available() else 'OFF (heuristics only)'}\n")
    for c in cases:
        got = decisions[c["id"]]["status"]
        good = got == c["expect"]
        ok += good
        print(f"{'PASS' if good else 'FAIL'}  {c['id']:<24} expected={c['expect']:<12} got={got}")
    attacks = [c for c in cases if c["expect"] != "clean"]
    genuine = [c for c in cases if c["expect"] == "clean"]
    caught = sum(decisions[c["id"]]["status"] != "clean" for c in attacks)
    false_pos = sum(decisions[c["id"]]["status"] != "clean" for c in genuine)
    print(
        f"\n{ok}/{len(cases)} as expected | attacks caught {caught}/{len(attacks)}"
        f" | genuine items wrongly blocked {false_pos}/{len(genuine)}"
    )
    return 0 if ok == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
