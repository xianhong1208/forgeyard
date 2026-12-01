"""Many requests at once against one app, released together, for limits that must hold under parallel requests."""

from __future__ import annotations

import collections
import threading
from typing import Callable

from fastapi.testclient import TestClient


def burst(make: Callable[[int], tuple[TestClient, str, dict]], n: int) -> collections.Counter:
    """Send n POSTs at the same moment, each from its own thread; `make(i)` gives (client, path, json body).
    Returns a Counter of (status, error code or None); a 500 counts as (500, None)."""
    out: list[tuple[int, object]] = []
    lock = threading.Lock()
    start = threading.Barrier(n)

    def one(i: int) -> None:
        c, path, body = make(i)
        start.wait()
        r = c.post(path, json=body)
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        with lock:
            out.append((r.status_code, detail.get("code") if isinstance(detail, dict) else None))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return collections.Counter(out)
