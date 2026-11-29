"""Upper bounds on real elapsed time in the tests leave room for a loaded host (FY-TIME-*).

Full runs on a busy shared host failed on bounds a little above what the fast case takes (2.08 s against 2.0 s,
3.56 s against 3.5 s). A bound under 5 s must carry a `# timing:` comment saying which two cases it tells apart and
why the margin is enough; see tests/timing_scan.py and docs/development.md ("Writing tests that do not flake").
"""

from __future__ import annotations

from pathlib import Path

from tests.timing_scan import LIMIT_S, scan_source, scan_tree

TESTS = Path(__file__).resolve().parent


def test_fy_time_001_every_short_upper_bound_on_elapsed_time_says_why():
    """FY-TIME-001: no test asserts an elapsed time below 5 s, or waits for a state with a deadline below 5 s,
    unless a `# timing:` comment on that line or right above it says what the bound tells apart."""
    bare = [b for b in scan_tree(TESTS) if not b.marked]
    assert not bare, "upper bounds on elapsed time below %g s without a `# timing:` comment:\n%s" % (
        LIMIT_S, "\n".join(f"  {b.path}:{b.line}  (< {b.bound:g} s)  {b.text}" for b in bare))


def test_fy_time_002_what_the_scan_counts():
    """FY-TIME-002: the scan finds elapsed time however it is written (inline, through variables, a dict entry or
    an attribute, reversed, a module constant, in a nested function), and short deadlines on waits; it skips bounds
    of 5 s and more, fake clocks, lower bounds and marked lines."""
    src = '''
import time
SHORT = 1.5
LONG = 8


def test_a(fake):
    t0 = time.monotonic()
    assert time.monotonic() - t0 < 2            # flag: inline
    took = time.monotonic() - t0
    assert took < SHORT                          # flag: through a variable and a module constant
    assert 3 > took                              # flag: reversed
    out = {}
    out["took"] = time.perf_counter() - t0
    assert out["took"] <= 4                      # flag: a dict entry
    assert took < LONG                           # long enough: skipped
    assert took >= 0.5                           # a lower bound: skipped
    assert fake.t - fake.t0 < 1                  # a fake clock: skipped

    def inner():
        assert time.monotonic() - t0 < 1         # flag: a nested function
    # timing: woken (0.1 s) vs the next recheck (2 s)
    assert took < 0.3                            # marked: by the comment above
    assert took < 0.3  # timing: same, on the line (marked)
    wait_until(lambda: True, "x", timeout=2)     # flag: a deadline on a wait
    wait_until(lambda: True, "x", 3)             # flag: positional
    wait_until(lambda: True, "x")                # the default 10 s: skipped
    assert ev.wait(1)                            # flag: an event's wait in an assert


async def test_b(loop):
    start = loop.time()
    self_took = loop.time() - start
    assert self_took < 1                         # flag: an event loop's clock
    await until(lambda: True, "x", timeout=0.5)  # flag: a deadline on an async wait
    assert ft.t - ft0 < 2                        # a fake clock: skipped
'''

    lines = src.splitlines()
    want_flagged = [i for i, text in enumerate(lines, 1) if "# flag" in text]
    want_marked = [i for i, text in enumerate(lines, 1) if "(marked)" in text or "# marked:" in text]
    got = scan_source(src)
    assert sorted(b.line for b in got if not b.marked) == want_flagged, [(b.line, b.text) for b in got]
    assert sorted(b.line for b in got if b.marked) == want_marked
    assert len(want_flagged) == 10 and len(want_marked) == 2
