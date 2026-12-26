"""The suite runs as tasks, and no test is skipped (#584).

One suite, several environments: a test that needs PostgreSQL cannot run on SQLite, the vision server's tests need
torch, and a few agent tests switch users and need root. Instead of skipping what does not apply, every test belongs
to the tasks named by its marker, and each task selects only its own tests:

    marker      tasks
    (none)      sqlite, postgres
    sqlite      sqlite
    postgres    postgres
    torch       torch      (the vision venv; the main venv does not collect these files)
    root        root       (run as root; SQLite)

The task comes from FORGEYARD_TASK, or from TEST_DATABASE_URL when that is unset (postgres when set, else sqlite), so
a plain `pytest` keeps working. A test that skips while running fails instead: a missing tool is a failure, not a
silent gap. scripts/check_shards.py then checks the reports of all tasks together: every collected test ran (union),
and each ran in exactly the tasks its marker names (intersection).

These are pytest hooks with no import of forgeyard: conftest.py imports them, and the torch task (run with
--noconftest in the vision venv) loads this module with `-p tests.tasks`."""
from __future__ import annotations

import os

import pytest

TASKS = ("sqlite", "postgres", "torch", "root")
ONLY = {"sqlite": "sqlite", "postgres": "postgres", "torch": "torch", "root": "root"}
DEFAULT = ("sqlite", "postgres")
# Files that import torch at the top: only the torch task collects them.
TORCH_FILES = ("test_vision_server.py", "test_transformers_server.py")


def current_task() -> str:
    task = os.environ.get("FORGEYARD_TASK") or ("postgres" if os.environ.get("TEST_DATABASE_URL") else "sqlite")
    if task not in TASKS:
        raise pytest.UsageError(f"FORGEYARD_TASK={task!r}: expected one of {', '.join(TASKS)}")
    return task


def tasks_of(item) -> tuple[str, ...]:
    """The tasks a test runs in, from its marker."""
    named = [m for m in ONLY if item.get_closest_marker(m) is not None]
    if len(named) > 1:
        raise pytest.UsageError(f"{item.nodeid}: more than one task marker ({', '.join(named)})")
    return (ONLY[named[0]],) if named else DEFAULT


def pytest_configure(config):
    for name, what in (("sqlite", "runs only in the SQLite task"), ("postgres", "runs only in the PostgreSQL task"),
                       ("torch", "runs only in the torch task (vision venv)"),
                       ("root", "runs only in the root task (switches users)")):
        config.addinivalue_line("markers", f"{name}: {what} (#584)")
    config._forgeyard_task = current_task()


def pytest_ignore_collect(collection_path, config):
    if collection_path.name in TORCH_FILES and config._forgeyard_task != "torch":
        return True
    return None


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """Before pytest-split: keep this task's tests, so the shards split the task, not the whole suite."""
    task = config._forgeyard_task
    config._forgeyard_tasks_of = {item.nodeid: list(tasks_of(item)) for item in items}
    keep = [item for item in items if task in config._forgeyard_tasks_of[item.nodeid]]
    other = [item for item in items if task not in config._forgeyard_tasks_of[item.nodeid]]
    config._forgeyard_selected = [item.nodeid for item in keep]
    if other:
        config.hook.pytest_deselected(items=other)
        items[:] = keep


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.skipped and not hasattr(report, "wasxfail"):
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
        report.outcome = "failed"
        report.longrepr = f"skipped in task {item.config._forgeyard_task}: {reason}. Tests do not skip (#584): " \
                          "mark the test with its task, or provide what it needs."
