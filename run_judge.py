"""Run the official judge_simulator.py with rate-limit protection.

The judge silently falls back to placeholder scores (5/5/5/5) whenever an LLM call
fails (429 / 503), which makes the average meaningless. This wrapper paces calls
and retries transient errors; it does not change any scoring logic.

Usage:
    GEMINI_API_KEY=... python3 run_judge.py [scenario]      # default: full_evaluation
Env:
    BOT_URL     bot base URL (default http://localhost:8080)
    JUDGE_PACE  seconds between LLM calls (default 4)
"""
import json
import os
import re
import sys
import time

import judge_simulator as js

js.BOT_URL = os.environ.get("BOT_URL", "http://localhost:8080")
PACE = float(os.environ.get("JUDGE_PACE", "4"))
BACKOFF = [5, 15, 30, 60, 90]
TRANSIENT = ("429", "500", "502", "503", "504", "timed out", "Timeout")

if not js.LLM_API_KEY and js.LLM_PROVIDER != "ollama":
    sys.exit("Set the API key first, e.g. GEMINI_API_KEY=... python3 run_judge.py")

llm = js.create_provider()
_orig = llm.complete
stats = {"calls": 0, "retries": 0, "failed": 0, "unparseable": 0}


SCORE_KEYS = ("specificity", "category_fit", "merchant_fit", "engagement_compulsion")


def parses_like_judge(text):
    """Same extraction the judge uses (regex + json.loads); True if it would get real scores."""
    m = re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return False
    try:
        data = json.loads(m.group())
    except Exception:  # noqa: BLE001
        return False
    try:  # the judge does int(...) on every score field; a reason string in a score slot breaks it
        for k in SCORE_KEYS + ("decision_quality",):
            int(data.get(k, 5))
    except (TypeError, ValueError):
        return False
    return all(k in data for k in SCORE_KEYS)


def complete(prompt, system=None):
    time.sleep(PACE)
    stats["calls"] += 1
    is_scoring = "judge" in (system or "").lower()
    bad_replies = 0
    for attempt in range(len(BACKOFF) + 1):
        try:
            out = _orig(prompt, system)
            if is_scoring and not parses_like_judge(out) and bad_replies < 5:
                bad_replies += 1
                stats["unparseable"] += 1
                print(f"[retry] LLM reply had no valid score JSON ({(out or '')[:60]!r}...) -> asking again")
                time.sleep(PACE)
                continue
            return out
        except Exception as e:  # noqa: BLE001
            if attempt < len(BACKOFF) and any(t in str(e) for t in TRANSIENT):
                stats["retries"] += 1
                print(f"[retry] {e} -> waiting {BACKOFF[attempt]}s")
                time.sleep(BACKOFF[attempt])
                continue
            stats["failed"] += 1
            raise


llm.complete = complete

# full_evaluation hides the judge's per-dimension reasons; show them (display only).
if os.environ.get("JUDGE_VERBOSE", "1") == "1":
    _orig_show = js.JudgeSimulator._score_and_display
    js.JudgeSimulator._score_and_display = lambda self, action, verbose=True: _orig_show(self, action, verbose=True)

scenario = sys.argv[1] if len(sys.argv) > 1 else "full_evaluation"
ok = js.JudgeSimulator(llm).run(scenario)
print(f"\nLLM calls: {stats['calls']}, transient retries: {stats['retries']}, "
      f"unparseable replies re-asked: {stats['unparseable']}, "
      f"failed after retries (scored with fallback 5s): {stats['failed']}")
sys.exit(0 if ok else 1)
