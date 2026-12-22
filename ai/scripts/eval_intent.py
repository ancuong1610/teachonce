"""Run the intent fixtures against the real model in TEACHONCE_PLAN_MODEL.

  cd ai && OPENROUTER_API_KEY=... TEACHONCE_PLAN_MODEL=... \
    uv run -q --python 3.12 python scripts/eval_intent.py

Prints pass or fail per case with the reason and time. The key is never printed.
"""

import sys
import time

from teachonce_ai.drafting import DraftingError, load_drafting_dependencies
from teachonce_ai.intent_cases import load_cases, run_case


def main() -> int:
    try:
        deps = load_drafting_dependencies("gmail-to-excel")
    except DraftingError as error:
        print(f"Cannot start: {error.message}")
        return 2
    print(f"model: {deps.model.model_id}")
    passed = 0
    cases = load_cases()
    total_start = time.monotonic()
    for case in cases:
        start = time.monotonic()
        try:
            ok, reason = run_case(case, deps)
        except Exception as error:  # report, never crash the whole run
            ok, reason = False, f"crashed: {type(error).__name__}"
        elapsed = time.monotonic() - start
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {case['name']:<36} {elapsed:6.1f}s  {reason}")
    print(f"{passed}/{len(cases)} passed in {time.monotonic() - total_start:.1f}s")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
