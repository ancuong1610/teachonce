"""Run the intent fixtures against the real model in TEACHONCE_PLAN_MODEL.

  cd ai && OPENROUTER_API_KEY=... TEACHONCE_PLAN_MODEL=... \
    uv run -q --python 3.12 python scripts/eval_intent.py [--changes] [--sheets]

Prints pass or fail per case with the reason and time. The key is never printed.
"""

import argparse
import sys
import time

from teachonce_ai.change_cases import load_change_cases, make_ready_draft, run_change_case
from teachonce_ai.drafting import DraftingError, load_drafting_dependencies
from teachonce_ai.intent_cases import load_cases, run_case


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate intent or change cases.")
    parser.add_argument(
        "--changes",
        action="store_true",
        help="Run workflow draft change cases instead of intent cases.",
    )
    parser.add_argument(
        "--sheets", action="store_true", help="Use the Google Sheets task and intent cases."
    )
    args = parser.parse_args(argv)
    task = "gmail-invoices-to-sheets" if args.sheets else "gmail-to-excel"

    try:
        deps = load_drafting_dependencies(task)
    except DraftingError as error:
        print(f"Cannot start: {error.message}")
        return 2
    print(f"model: {deps.model.model_id}")
    passed = 0
    total_start = time.monotonic()

    if args.changes:
        intent_cases = load_cases(task)
        base_packet = intent_cases[0]["packet"]
        try:
            ready_draft = make_ready_draft(base_packet, deps)
        except DraftingError as error:
            print(f"Cannot build base draft: {error.message}")
            return 2
        cases = load_change_cases()
        for case in cases:
            start = time.monotonic()
            try:
                ok, reason = run_change_case(case, ready_draft, base_packet, deps)
            except Exception as error:  # report, never crash the whole run
                ok, reason = False, f"crashed: {type(error).__name__}"
            elapsed = time.monotonic() - start
            passed += ok
            print(f"{'PASS' if ok else 'FAIL'}  {case['name']:<40} {elapsed:6.1f}s  {reason}")
    else:
        cases = load_cases(task)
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
