"""What one shard of a split test run collected and ran, for scripts/check_shards.py.

CI and tools/push_after_full_suite.sh run the suite as N shards (pytest-split: `--splits N --group i`). With
FORGEYARD_SHARD_REPORT=<file> each shard writes every test id it collected (the whole suite, before the split
deselects the other shards' tests) and the outcome of each test it ran. check_shards.py then proves that the
shards together ran every collected test exactly once, and that none failed. These are pytest hooks; conftest.py
imports them."""
from __future__ import annotations

import json
import os

import pytest

REPORT_ENV = "FORGEYARD_SHARD_REPORT"

_collected: list[str] = []
_outcomes: dict[str, str] = {}


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """Runs before pytest-split (trylast) and before -k/-m deselect: the whole collected suite."""
    _collected[:] = [item.nodeid for item in items]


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
    report = {"splits": getattr(option, "splits", None), "group": getattr(option, "group", None),
              "exitstatus": int(exitstatus), "collected": _collected, "outcomes": _outcomes}
    with open(path, "w") as fh:
        json.dump(report, fh)
