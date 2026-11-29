"""Find upper-bound assertions on real elapsed time in the test files (FY-TIME-001).

A test that asserts "this took less than N seconds" on the wall clock fails on a loaded host when N is close to
what the fast case takes (FY-FW-004 waited 2.08 s against 2.0 s; FY-RFM-015 3.56 s against 3.5 s). Bounds of
5 s and more leave room; a shorter one must say, in a `# timing:` comment on its line or in the comment lines right
above it, which two cases it tells apart and why the margin holds on a busy machine. See docs/development.md
("Writing tests that do not flake").

What counts as elapsed time: a value computed from `time.monotonic()`, `time.perf_counter()`, `time.time()` or an
event loop's `.time()` in the same function (or an enclosing one), followed through assignments, including
`d["key"] = <elapsed>` and `self.attr = <elapsed>`. A fake clock (`ft.t`) is not real time and is not counted.

A deadline on a wait for a state is an upper bound too: `wait_until(..., timeout=N)`, `until(..., timeout=N)`,
`converge(..., timeout=N)`, `_wait(..., timeout=N)` and `assert <event>.wait(N)` are counted the same way.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

LIMIT_S = 5.0
CLOCKS = {"monotonic", "perf_counter", "time", "monotonic_ns", "perf_counter_ns"}
WAITS = {"wait_until": 2, "until": 2, "converge": 2, "_wait": None}   # name -> position of `timeout` (None: keyword only)
MARK = "# timing:"


@dataclass(frozen=True)
class Bound:
    path: str
    line: int
    bound: float
    text: str
    marked: bool


def _is_clock_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or node.args or node.keywords:
        return False
    f = node.func
    if isinstance(f, ast.Attribute) and f.attr in CLOCKS:
        # time.monotonic(), loop.time(), asyncio.get_running_loop().time(); not datetime.time() or x.time(arg)
        return not (isinstance(f.value, ast.Name) and f.value.id in {"datetime", "dt"})
    return isinstance(f, ast.Name) and f.id in {"monotonic", "perf_counter"}


def _key(node: ast.AST) -> str | None:
    """A stable name for an assignable place: `x`, `self.x`, `d["k"]` (any d), `d[-1]["k"]`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return "." + node.attr
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return "[" + node.slice.value + "]"
    return None


def _tainted(node: ast.AST, names: set[str]) -> bool:
    for sub in ast.walk(node):
        if _is_clock_call(sub):
            return True
        k = _key(sub)
        if k is not None and k in names and not (isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store)):
            return True
    return False


def _targets(node: ast.AST) -> list[ast.AST]:
    if isinstance(node, ast.Assign):
        out: list[ast.AST] = []
        for t in node.targets:
            out.extend(t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t])
        return out
    if isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        return [node.target]
    if isinstance(node, ast.NamedExpr):
        return [node.target]
    return []


def _value(node: ast.AST) -> ast.AST | None:
    return getattr(node, "value", None) if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) else None


def _number(node: ast.AST, consts: dict[str, float]) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    if isinstance(node, ast.BinOp):
        a, b = _number(node.left, consts), _number(node.right, consts)
        if a is not None and b is not None:
            try:
                return float(eval(compile(ast.Expression(ast.BinOp(ast.Constant(a), node.op, ast.Constant(b))), "", "eval")))
            except Exception:
                return None
    return None


def _scope_taint(body_nodes: list[ast.AST], inherited: set[str]) -> set[str]:
    names = set(inherited)
    assigns = [n for root in body_nodes for n in ast.walk(root) if _value(n) is not None]
    changed = True
    while changed:
        changed = False
        for a in assigns:
            if _tainted(_value(a), names):
                for t in _targets(a):
                    k = _key(t)
                    if k is not None and k not in names:
                        names.add(k)
                        changed = True
    return names


def scan_source(source: str, path: str = "<src>") -> list[Bound]:
    tree = ast.parse(source)
    lines = source.splitlines()
    consts: dict[str, float] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            v = _number(n.value, consts)
            if v is not None:
                consts[n.targets[0].id] = v

    def marked(*linenos: int) -> bool:
        """A `# timing:` comment on the line, or in the block of comment lines right above it."""
        for ln in linenos:
            if 1 <= ln <= len(lines) and MARK in lines[ln - 1]:
                return True
            i = ln - 1
            while 1 <= i and lines[i - 1].lstrip().startswith("#"):
                if MARK in lines[i - 1]:
                    return True
                i -= 1
        return False

    found: list[Bound] = []
    seen: set[tuple[int, int]] = set()

    def deadline(call: ast.Call, in_assert: bool) -> float | None:
        f = call.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if name in WAITS:
            for kw in call.keywords:
                if kw.arg == "timeout":
                    return _number(kw.value, consts)
            pos = WAITS[name]
            if pos is not None and len(call.args) > pos:
                return _number(call.args[pos], consts)
            return None
        if in_assert and name == "wait" and isinstance(f, ast.Attribute) and len(call.args) == 1 and not call.keywords:
            return _number(call.args[0], consts)   # assert event.wait(N)
        return None

    def note(node: ast.AST, bound: float, stmt: ast.AST) -> None:
        if (node.lineno, node.col_offset) in seen:
            return
        seen.add((node.lineno, node.col_offset))
        found.append(Bound(path, node.lineno, bound, lines[node.lineno - 1].strip(), marked(node.lineno, stmt.lineno)))

    def visit(func: ast.AST, inherited: set[str]) -> None:
        names = _scope_taint(list(ast.iter_child_nodes(func)), inherited)
        own = list(_own_nodes(func))
        asserts = [n for n in own if isinstance(n, ast.Assert)]
        assert_of = {id(c): a for a in asserts for c in ast.walk(a.test) if isinstance(c, ast.Call)}
        for call in (n for n in own if isinstance(n, ast.Call)):
            bound = deadline(call, in_assert=id(call) in assert_of)
            if bound is not None and bound < LIMIT_S:
                note(call, bound, assert_of.get(id(call), call))
        for node in asserts:
            for cmp in (c for c in ast.walk(node.test) if isinstance(c, ast.Compare)):
                operands = [cmp.left, *cmp.comparators]
                for i, op in enumerate(cmp.ops):
                    left, right = operands[i], operands[i + 1]
                    if isinstance(op, (ast.Lt, ast.LtE)):
                        timed, limit = left, right
                    elif isinstance(op, (ast.Gt, ast.GtE)):
                        timed, limit = right, left
                    else:
                        continue
                    bound = _number(limit, consts)
                    if bound is None or bound >= LIMIT_S or not _tainted(timed, names):
                        continue
                    note(cmp, bound, node)
        for inner in own:
            if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(inner, names)

    top = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    module_names = _scope_taint(top, set())
    for fn in _own_nodes(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit(fn, module_names)
    return sorted(found, key=lambda b: b.line)


def _own_nodes(func: ast.AST):
    """Every node under `func` (a function, or the module with its classes), not descending into nested functions or
    lambdas: nested functions are visited on their own; a lambda's body is only ever reached through the assert or
    call that holds it."""
    stack = list(ast.iter_child_nodes(func))
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(n))


def scan_tree(root: Path) -> list[Bound]:
    out: list[Bound] = []
    for p in sorted(root.rglob("*.py")):
        if "fixtures" in p.parts:
            continue
        out.extend(scan_source(p.read_text(encoding="utf-8"), str(p.relative_to(root.parent))))
    return out


if __name__ == "__main__":
    for b in scan_tree(Path(__file__).resolve().parent):
        print(f"{b.path}:{b.line}\t< {b.bound:g}\t{'marked' if b.marked else 'UNMARKED'}\t{b.text}")
