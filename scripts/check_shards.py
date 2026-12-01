#!/usr/bin/env python3
"""One result for a test suite run as N shards: did the shards together run the whole suite, once, and pass?

    python scripts/check_shards.py --splits N shard-1.json … shard-N.json

Each file is what tests/shard_report.py wrote for one shard (FORGEYARD_SHARD_REPORT). Fails (exit 1) when a
shard's report is missing, a shard collected a different suite than the others, a collected test ran in no shard
or in two, a test failed or errored, or a shard's pytest ended with a non-zero status. Standard library only: the
CI job that runs it has no project environment."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

SHOWN = 20


def check(splits: int, reports: list[dict]) -> tuple[list[str], str]:
    """(problems, summary line). No problems: the whole suite ran once and passed."""
    problems = []
    groups = Counter(r.get("group") for r in reports)
    for g in range(1, splits + 1):
        if groups[g] == 0:
            problems.append(f"no report from shard {g}/{splits}")
        elif groups[g] > 1:
            problems.append(f"{groups[g]} reports from shard {g}/{splits}")
    for r in reports:
        if r.get("splits") != splits or r.get("group") not in range(1, splits + 1):
            problems.append(f"a report from shard {r.get('group')}/{r.get('splits')}, expected one of 1..{splits}/{splits}")
    if not reports:
        return problems, "no shard reports"
    suite = reports[0]["collected"]
    if not suite:
        problems.append("the shards collected no tests")
    for r in reports[1:]:
        if set(r["collected"]) != set(suite):
            problems.append(f"shard {r.get('group')} collected another suite ({len(r['collected'])} tests, "
                            f"shard {reports[0].get('group')}: {len(suite)})")
    ran = Counter(t for r in reports for t in r["outcomes"])
    missing = [t for t in suite if ran[t] == 0]
    twice = sorted(t for t, n in ran.items() if n > 1)
    for label, ids in (("ran in no shard", missing), ("ran in more than one shard", twice)):
        if ids:
            problems.append(f"{len(ids)} test(s) {label}: " + ", ".join(ids[:SHOWN]) + (" …" if len(ids) > SHOWN else ""))
    outcomes = {t: o for r in reports for t, o in r["outcomes"].items()}
    counts = Counter(outcomes.values())
    bad = sorted(t for t, o in outcomes.items() if o in ("failed", "error"))
    if bad:
        problems.append(f"{len(bad)} test(s) failed: " + ", ".join(f"{t} ({outcomes[t]})" for t in bad[:SHOWN])
                        + (" …" if len(bad) > SHOWN else ""))
    for r in reports:
        if r.get("exitstatus") != 0 and not bad:
            problems.append(f"shard {r.get('group')}: pytest ended with status {r.get('exitstatus')}")
    summary = (f"{len(reports)} of {splits} shards: {len(suite)} tests collected, {len(outcomes)} ran: "
               f"{counts['passed']} passed, {counts['skipped']} skipped, {counts['failed']} failed, "
               f"{counts['error']} errors")
    return problems, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--splits", type=int, required=True)
    parser.add_argument("reports", nargs="*", type=Path)
    args = parser.parse_args(argv)
    reports = [json.loads(path.read_text()) for path in args.reports]
    problems, summary = check(args.splits, reports)
    print(summary)
    for p in problems:
        print(f"PROBLEM: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
