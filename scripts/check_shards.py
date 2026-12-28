#!/usr/bin/env python3
"""One result for a test suite run as N shards: did the shards together run the whole suite, once, and pass?

    python scripts/check_shards.py --splits N shard-1.json … shard-N.json      (the shards of one task)
    python scripts/check_shards.py --tasks sqlite,postgres,torch,root <every report of every task>   (#584)

--tasks checks each task's shards as above, then the tasks together (tests/tasks.py): every collected test ran
(union) and each ran in exactly the tasks its marker names, no more and no fewer (intersection). No test may skip.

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
    tasks = {r.get("task") for r in reports}
    if len(tasks) > 1:
        problems.append(f"reports from more than one task: {', '.join(sorted(map(str, tasks)))}")
    outcomes = {t: o for r in reports for t, o in r["outcomes"].items()}
    counts = Counter(outcomes.values())
    skipped = sorted(t for t, o in outcomes.items() if o == "skipped")
    if skipped:
        problems.append(f"{len(skipped)} test(s) skipped (tests do not skip, #584): " + ", ".join(skipped[:SHOWN])
                        + (" …" if len(skipped) > SHOWN else ""))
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


def check_tasks(reports: list[dict], required: tuple[str, ...] = ()) -> tuple[list[str], str]:
    """All tasks together: each task's shards ran its tests once and passed; every test ran in exactly its tasks."""
    problems, lines = [], []
    by_task: dict[str, list[dict]] = {}
    for r in reports:
        by_task.setdefault(r.get("task") or "?", []).append(r)
    for task, rs in sorted(by_task.items()):
        p, summary = check(rs[0].get("splits") or 1, rs)
        problems += [f"task {task}: {x}" for x in p]
        lines.append(f"task {task}: {summary}")
    expected: dict[str, frozenset] = {}
    for r in reports:
        for test, ts in r.get("tasks_of", {}).items():
            ts = frozenset(ts)
            if expected.setdefault(test, ts) != ts:
                problems.append(f"{test}: the tasks disagree on its tasks ({sorted(expected[test])} and {sorted(ts)})")
    if not expected:
        problems.append("no report names the tasks of its tests")
    for task in required:
        if task not in by_task:
            problems.append(f"no report from task {task} (required)")
    needed = (set().union(*expected.values()) if expected else set()) - set(required)
    for task in sorted(needed - set(by_task)):
        problems.append(f"no report from task {task}, which {sum(task in v for v in expected.values())} test(s) need")
    ran: dict[str, set] = {}
    for r in reports:
        for test in r["outcomes"]:
            ran.setdefault(test, set()).add(r.get("task"))
    wrong = sorted(t for t in expected if ran.get(t, set()) != expected[t])
    if wrong:
        problems.append(f"{len(wrong)} test(s) did not run in exactly their tasks: " + ", ".join(
            f"{t} (ran in {sorted(ran.get(t, set()))}, expected {sorted(expected[t])})" for t in wrong[:SHOWN])
            + (" …" if len(wrong) > SHOWN else ""))
    unknown = sorted(set(ran) - set(expected))
    if unknown:
        problems.append(f"{len(unknown)} test(s) ran without a known task: " + ", ".join(unknown[:SHOWN]))
    lines.append(f"all tasks: {len(expected)} tests, {sum(len(v) for v in expected.values())} runs expected, "
                 f"{sum(len(v) for v in ran.values())} ran")
    return problems, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--splits", type=int)
    mode.add_argument("--tasks", help="the tasks that must have reported, comma-separated (sqlite,postgres,torch,root): "
                                      "the reports of every task, checked for union and intersection")
    parser.add_argument("reports", nargs="*", type=Path)
    args = parser.parse_args(argv)
    reports = [json.loads(path.read_text()) for path in args.reports]
    problems, summary = check_tasks(reports, tuple(args.tasks.split(","))) if args.tasks else check(args.splits, reports)
    print(summary)
    for p in problems:
        print(f"PROBLEM: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
