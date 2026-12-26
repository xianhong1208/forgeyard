"""What one shard of a split test run collected and ran, for scripts/check_shards.py.

CI and tools/push_after_full_suite.sh run the suite as N shards (pytest-split: `--splits N --group i`). With
FORGEYARD_SHARD_REPORT=<file> each shard writes its task (tests/tasks.py), the tests that task selected (before the
split deselects the other shards' tests), the tasks of every collected test, and the outcome of each test it ran. check_shards.py then proves that the
shards together ran every collected test exactly once, and that none failed. These are pytest hooks; conftest.py
imports them."""
from __future__ import annotations

import json
import os


REPORT_ENV = "FORGEYARD_SHARD_REPORT"

_outcomes: dict[str, str] = {}


def pytest_runtest_logreport(report):
    if report.failed:
        _outcomes[report.nodeid] = "failed" if report.when == "call" else "error"
    elif report.skipped:
        _outcomes[report.nodeid] = "skipped"
    elif report.when == "call":
        _outcomes[report.nodeid] = "passed"


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get(REPORT_ENV)
    if not path:
        return
    option = session.config.option
    config = session.config
    # tests/tasks.py: what this task selected (before the split), and every collected test's tasks (#584).
    report = {"splits": getattr(option, "splits", None) or 1, "group": getattr(option, "group", None) or 1,
              "task": getattr(config, "_forgeyard_task", None), "exitstatus": int(exitstatus),
              "collected": getattr(config, "_forgeyard_selected", []),
              "tasks_of": getattr(config, "_forgeyard_tasks_of", {}), "outcomes": _outcomes}
    with open(path, "w") as fh:
        json.dump(report, fh)
