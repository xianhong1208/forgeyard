"""Test IDs (`FY-<AREA>-NNN`) are unique across the suite (FY-IDS-*, #482).

A test carries its ID twice: in its name (`test_fy_rl_006_…` is FY-RL-006) and at the start of its docstring
("FY-RL-006: …"). IDs named later in a docstring are references to other tests and do not count.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

TESTS = Path(__file__).resolve().parent
NAME = re.compile(r"^test_fy_([a-z0-9]+(?:_[a-z0-9]+)*?)_(\d{3,})(?:_|$)")
DOC = re.compile(r"^(FY-[A-Z0-9]+(?:-[A-Z0-9]+)*?-\d{3,})\b")


def ids_of(source: str) -> list[tuple[str, int]]:
    """(ID, line) of every test function in a module: the ID in its name and the one its docstring starts with (once,
    when both say the same)."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test"):
            continue
        found = []
        if m := NAME.match(node.name):
            found.append(f"FY-{m.group(1).upper().replace('_', '-')}-{m.group(2)}")
        if m := DOC.match(ast.get_docstring(node) or ""):
            found.append(m.group(1))
        out += [(i, node.lineno) for i in dict.fromkeys(found)]
    return out


def duplicates(files: dict[str, str]) -> dict[str, list[str]]:
    """{ID: ["path:line", …]} for every ID that more than one test carries."""
    where = defaultdict(list)
    for path, source in files.items():
        for test_id, line in ids_of(source):
            where[test_id].append(f"{path}:{line}")
    return {i: places for i, places in sorted(where.items()) if len(places) > 1}


def test_fy_ids_001_every_test_id_is_used_once():
    """FY-IDS-001: no two tests under tests/ carry the same ID, in their names or at the start of their docstrings."""
    files = {str(p.relative_to(TESTS.parent)): p.read_text(encoding="utf-8") for p in sorted(TESTS.rglob("*.py"))}
    found = duplicates(files)
    assert not found, "test IDs used more than once (take the next free number of the area):\n" + "\n".join(
        f"  {i}: {', '.join(places)}" for i, places in found.items())


def test_fy_ids_002_what_the_check_counts():
    """FY-IDS-002: an ID counts from a test's name or from the start of its docstring, in plain, async and class test
    functions; a duplicate names both places; an ID referred to later in a docstring, or outside a test, is no
    duplicate."""
    a = '''
def test_fy_rl_006_one():
    """FY-RL-006: one."""


async def test_fy_gw_001_two():
    """FY-GW-001: two, like FY-RL-006 (a reference)."""


def helper_fy_rl_007():
    """FY-RL-007: not a test."""


def test_plain():
    """Checks what FY-RL-006 leaves out."""
'''
    b = '''
class TestThing:
    def test_fy_rl_006_again(self):
        """FY-RL-006: the same ID in another file."""


def test_other():
    """FY-GW-001: only the docstring says it."""


def test_fy_m4_010_name_only():
    pass
'''
    assert sorted(ids_of(b)) == [("FY-GW-001", 7), ("FY-M4-010", 11), ("FY-RL-006", 3)]
    assert duplicates({"a.py": a, "b.py": b}) == {"FY-GW-001": ["a.py:6", "b.py:7"], "FY-RL-006": ["a.py:2", "b.py:3"]}
    assert duplicates({"a.py": a}) == {}
