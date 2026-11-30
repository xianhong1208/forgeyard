"""Request outcomes for the error-rate alerts (1.6.4, #191; forgeyard/notify/events.py): the last 5 minutes of /v1
answers, in memory. Here, beside the gateway, so the gateway never imports the notifications package.

`gateway.error_rate` looks at every /v1 request, `provider.errors` at those a provider answered. A ring of 10 slots
of 30 seconds holds, per target ("local" or "pm:<provider model id>"), how many requests ended and how many of them
with a 5xx (an upstream error, a timeout, a connection error: the gateway answers those with 502, 503 or 504). Not the
request log: these work with the request log off, and cost nothing to read. A server restart empties them, which is
fine for a 5-minute window.

Counting happens only while notifications are on (`active`, set by the alert evaluator while at least one channel is
turned on): a server without a channel does no work per request here. When on, a request costs one dict update
under a lock: about 1 µs (0.18 µs while off, an empty function call being 0.15 µs; 7 runs of a million calls), next
to a request's milliseconds.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

SLOT_SECONDS = 30.0
SLOTS = 10            # 5 minutes


class Counters:
    def __init__(self) -> None:
        self.active = False
        self._lock = threading.Lock()
        self._slots: list[tuple[int, dict[str, list[int]]]] = []   # (slot number, {target: [total, errors]})

    def reset(self) -> None:
        with self._lock:
            self.active = False
            self._slots = []

    def note(self, target: Optional[str], status: int, now: Optional[float] = None) -> None:
        """One finished /v1 request. Never raises: a counting bug must not fail a request."""
        if not self.active:
            return
        try:
            slot = int((time.monotonic() if now is None else now) // SLOT_SECONDS)
            key = target or "local"
            err = 1 if status >= 500 else 0
            with self._lock:
                if not self._slots or self._slots[-1][0] != slot:
                    self._slots.append((slot, {}))
                    if len(self._slots) > SLOTS:
                        del self._slots[0]
                c = self._slots[-1][1].setdefault(key, [0, 0])
                c[0] += 1
                c[1] += err
        except Exception:  # noqa: BLE001
            pass

    def window(self, now: Optional[float] = None) -> dict[str, tuple[int, int]]:
        """{target: (requests, errors)} over the last 5 minutes."""
        current = int((time.monotonic() if now is None else now) // SLOT_SECONDS)
        out: dict[str, list[int]] = {}
        with self._lock:
            for slot, counts in self._slots:
                if current - slot >= SLOTS:
                    continue
                for key, (total, errors) in counts.items():
                    o = out.setdefault(key, [0, 0])
                    o[0] += total
                    o[1] += errors
        return {k: (v[0], v[1]) for k, v in out.items()}


counters = Counters()


def reset() -> None:
    counters.reset()
