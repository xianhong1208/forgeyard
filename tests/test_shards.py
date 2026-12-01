"""The backend suite runs as shards (CI and tools/push_after_full_suite.sh), and one check proves the shards
together ran the whole suite once and passed: scripts/check_shards.py over the reports tests/shard_report.py
writes."""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_shards", ROOT / "scripts" / "check_shards.py")
check_shards = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_shards)
check, main = check_shards.check, check_shards.main
SUITE = ["tests/test_a.py::test_1", "tests/test_a.py::test_2", "tests/test_b.py::test_3", "tests/test_b.py::test_4"]


def _report(group, outcomes, splits=2, collected=SUITE, exitstatus=0):
    return {"splits": splits, "group": group, "exitstatus": exitstatus, "collected": list(collected),
            "outcomes": outcomes}


def _two_good_shards():
    return [_report(1, {SUITE[0]: "passed", SUITE[1]: "skipped"}),
            _report(2, {SUITE[2]: "passed", SUITE[3]: "passed"})]


def test_fy_shard_001_shards_that_ran_the_whole_suite_once_pass():
    """FY-SHARD-001: every collected test ran in exactly one shard and none failed: no problem, and the summary
    counts the whole suite."""
    problems, summary = check(2, _two_good_shards())
    assert problems == []
    assert summary == "2 of 2 shards: 4 tests collected, 4 ran: 3 passed, 1 skipped, 0 failed, 0 errors"


def test_fy_shard_002_a_missing_or_doubled_shard_fails():
    """FY-SHARD-002: a shard that wrote no report (it crashed, or was never started) fails the check, and so does
    a report from a split into another number of shards."""
    reports = _two_good_shards()
    problems, _ = check(2, reports[:1])
    assert any("no report from shard 2/2" in p for p in problems)
    problems, _ = check(2, [reports[0], reports[0], reports[1]])
    assert any("2 reports from shard 1/2" in p for p in problems)
    problems, _ = check(3, reports)
    assert any("no report from shard 3/3" in p for p in problems) and any("expected one of" in p for p in problems)


def test_fy_shard_003_a_test_that_ran_nowhere_or_twice_fails():
    """FY-SHARD-003: the split must not drop a test, nor run one twice."""
    dropped = [_report(1, {SUITE[0]: "passed", SUITE[1]: "passed"}), _report(2, {SUITE[2]: "passed"})]
    problems, _ = check(2, dropped)
    assert any("1 test(s) ran in no shard: tests/test_b.py::test_4" in p for p in problems)
    twice = [_report(1, {SUITE[0]: "passed", SUITE[1]: "passed", SUITE[2]: "passed"}),
             _report(2, {SUITE[2]: "passed", SUITE[3]: "passed"})]
    problems, _ = check(2, twice)
    assert any("ran in more than one shard: tests/test_b.py::test_3" in p for p in problems)


def test_fy_shard_004_a_failure_or_error_in_any_shard_fails():
    """FY-SHARD-004: a failed test, or an error in a setup or teardown, fails the whole result."""
    for outcome in ("failed", "error"):
        reports = _two_good_shards()
        reports[1]["outcomes"][SUITE[3]] = outcome
        reports[1]["exitstatus"] = 1
        problems, summary = check(2, reports)
        assert problems == [f"1 test(s) failed: {SUITE[3]} ({outcome})"]
        assert f"1 {'failed' if outcome == 'failed' else 'errors'}" in summary


def test_fy_shard_005_shards_that_collected_different_suites_fail():
    """FY-SHARD-005: every shard must have collected the same suite (the split is only valid then); a shard that
    collected fewer tests (an import that failed only there) fails the check."""
    reports = _two_good_shards()
    reports[1]["collected"] = SUITE[:3]
    problems, _ = check(2, reports)
    assert any("shard 2 collected another suite (3 tests, shard 1: 4)" in p for p in problems)


def test_fy_shard_006_a_shard_that_ended_badly_without_a_failed_test_fails():
    """FY-SHARD-006: pytest's own status counts too (an internal error, an interrupted run), and shards that
    collected nothing at all are not a passing suite."""
    reports = _two_good_shards()
    reports[0]["exitstatus"] = 3
    problems, _ = check(2, reports)
    assert problems == ["shard 1: pytest ended with status 3"]
    empty = [_report(1, {}, collected=[]), _report(2, {}, collected=[])]
    assert check(2, empty)[0] == ["the shards collected no tests"]


def test_fy_shard_007_the_script_reads_the_report_files(tmp_path, capsys):
    """FY-SHARD-007: the command line: exit 0 with the summary for good shards, 1 with the problems otherwise; a
    report that cannot be read stops it with an error."""
    paths = []
    for r in _two_good_shards():
        paths.append(tmp_path / f"shard-{r['group']}.json")
        paths[-1].write_text(json.dumps(r))
    assert main(["--splits", "2", *map(str, paths)]) == 0
    assert "4 tests collected" in capsys.readouterr().out
    assert main(["--splits", "2", str(paths[0])]) == 1
    assert "PROBLEM: no report from shard 2/2" in capsys.readouterr().out
    # The CI job's glob matched nothing (no shard uploaded a report): the literal path cannot be read.
    with pytest.raises(FileNotFoundError):
        main(["--splits", "2", str(tmp_path / "missing" / "shard-*.json")])


def test_fy_shard_008_real_pytest_split_shards_report_and_check(tmp_path):
    """FY-SHARD-008: end to end with pytest-split and the hooks in tests/shard_report.py: a small suite split in
    two shards (by stored durations) runs every test once, the reports say so, a dropped shard is caught, and so is
    a run that -k narrowed."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text(
        "from tests.shard_report import pytest_collection_modifyitems, pytest_runtest_logreport, "
        "pytest_sessionfinish  # noqa: F401\n")
    (suite / "test_one.py").write_text("import pytest\n\ndef test_a():\n    pass\n\ndef test_b():\n    pass\n\n"
                                       "@pytest.mark.skip\ndef test_c():\n    pass\n")
    (suite / "test_two.py").write_text("def test_d():\n    pass\n\ndef test_e():\n    pass\n")
    durations = tmp_path / "durations.json"
    durations.write_text(json.dumps({f"test_one.py::test_{n}": 1.0 for n in "abc"}
                                    | {f"test_two.py::test_{n}": 1.5 for n in "de"}))
    reports = []
    for group in (1, 2):
        out = tmp_path / f"shard-{group}.json"
        env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "FORGEYARD_SHARD_REPORT": str(out)}
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(suite),
                              "--splits", "2", "--group", str(group), "--durations-path", str(durations), str(suite)],
                             cwd=suite, env=env, capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, run.stdout + run.stderr
        reports.append(json.loads(out.read_text()))
    assert [len(r["outcomes"]) for r in reports] == [3, 2] and all(len(r["collected"]) == 5 for r in reports)
    problems, summary = check(2, reports)
    assert problems == [] and summary.endswith("5 ran: 4 passed, 1 skipped, 0 failed, 0 errors")
    problems, _ = check(2, reports[:1])
    assert any("ran in no shard" in p for p in problems)
    # Every collected test counts, before -k or -m deselect any: a filtered run is not the whole suite.
    out = tmp_path / "filtered.json"
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(suite),
                          "-k", "not test_e", str(suite)], cwd=suite, timeout=120, capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "FORGEYARD_SHARD_REPORT": str(out)})
    assert run.returncode == 0, run.stdout + run.stderr
    filtered = json.loads(out.read_text()) | {"splits": 1, "group": 1}
    assert len(filtered["collected"]) == 5
    assert check(1, [filtered])[0] == ["1 test(s) ran in no shard: test_two.py::test_e"]
    # A failing test and an error in a fixture's teardown are reported as such.
    (suite / "test_three.py").write_text("import pytest\n\n@pytest.fixture\ndef broken():\n    yield\n"
                                         "    raise RuntimeError('teardown')\n\ndef test_f():\n    assert False\n\n"
                                         "def test_g(broken):\n    pass\n")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(suite),
                          str(suite / "test_three.py")], cwd=suite, timeout=120, capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "FORGEYARD_SHARD_REPORT": str(out)})
    assert run.returncode == 1
    broken = json.loads(out.read_text()) | {"splits": 1, "group": 1}
    assert broken["outcomes"] == {"test_three.py::test_f": "failed", "test_three.py::test_g": "error"}


def test_fy_shard_009_ci_runs_every_shard_and_requires_the_combined_result():
    """FY-SHARD-009: in ci.yml each database's suite runs as shards 1..N with `--splits N` and the committed
    durations; the required checks `backend` and `backend-postgres` always run after them (never skipped, which
    GitHub would count as passed), fail unless every shard succeeded, and run check_shards.py for the same N."""
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    for shards, required, artifact in (("backend-tests", "backend", "backend-sqlite-shard-"),
                                       ("backend-postgres-tests", "backend-postgres", "backend-postgres-shard-")):
        groups = jobs[shards]["strategy"]["matrix"]["group"]
        assert jobs[shards]["strategy"]["fail-fast"] is False
        pytest_runs = [s["run"] for s in jobs[shards]["steps"] if "-m pytest" in s.get("run", "")]
        assert len(pytest_runs) == 1
        n = int(re.search(r"--splits (\d+) ", pytest_runs[0]).group(1))
        assert groups == list(range(1, n + 1)) and n > 1
        assert "--group ${{ matrix.group }}" in pytest_runs[0] and "--durations-path tests/durations.json" in pytest_runs[0]
        uploads = [s for s in jobs[shards]["steps"] if s.get("uses", "").startswith("actions/upload-artifact")]
        assert uploads[0]["if"] == "always()" and uploads[0]["with"]["name"].startswith(artifact)
        job = jobs[required]
        assert job["needs"] == shards and job["if"] == "always()"
        runs = [s.get("run", "") for s in job["steps"]]
        assert f"python3 scripts/check_shards.py --splits {n} shards/shard-*.json" in runs
        assert any(s.get("env", {}).get("RESULT") == f"${{{{ needs.{shards}.result }}}}" for s in job["steps"])
        assert 'test "$RESULT" = success' in runs
    durations = json.loads((ROOT / "tests" / "durations.json").read_text())
    assert durations and all(k.startswith("tests/") and v >= 0 for k, v in durations.items())
