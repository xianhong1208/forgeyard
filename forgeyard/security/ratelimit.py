"""In-memory rate limits (one process; M0 runs a single server).

- A global per-IP budget for the API (fixed one-minute windows).
- Sign-in failures, per account and per IP. Past the free failures each further try has to
  wait, doubling up to five minutes. Nothing is ever locked permanently, so an attacker
  cannot lock the owner out by guessing; a correct password after the wait still works.

A try is counted as a failure the moment it starts (begin_login), before the password or token is checked, and handed
back when it turns out not to be one (Try.succeeded / Try.not_counted). So requests sent at the same moment cannot all
pass the limit before any of them is counted (1.4.6): the check takes tens of milliseconds, and counting after it let
40 parallel guesses through where 5 were allowed. A try that is never settled (an error half-way) stays counted.

A limited request gets 429 with Retry-After. It never ends the session: the UI treats 429
as "wait", not as "signed out".
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

MAX_DELAY = 300.0
IP_WINDOW = 15 * 60.0


@dataclass
class _Failures:
    count: int = 0
    last: float = 0.0
    times: list[float] = field(default_factory=list)


class RateLimiter:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[int, int]] = {}
        self._accounts: dict[str, _Failures] = {}
        self._ips: dict[str, _Failures] = {}

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
            self._accounts.clear()
            self._ips.clear()

    # ------------------------------------------------------------- global budget
    def hit(self, key: str, per_minute: int) -> float:
        """Count one request. Returns 0 if allowed, else seconds until the next window."""
        if per_minute <= 0:
            return 0.0
        now = self._clock()
        window = int(now // 60)
        with self._lock:
            start, count = self._windows.get(key, (window, 0))
            if start != window:
                start, count = window, 0
            count += 1
            self._windows[key] = (start, count)
            if len(self._windows) > 50_000:  # forget old windows
                self._windows = {k: v for k, v in self._windows.items() if v[0] == window}
        if count > per_minute:
            return (window + 1) * 60 - now
        return 0.0

    # ------------------------------------------------------------- sign-in
    def begin_login(self, account: str, ip: str, free: int, ip_limit: int) -> "Try":
        """Start a sign-in try for `account` (a password, a token; the doors without an account use a name of their
        own, such as "__join__"). Try.wait > 0: refused, nothing counted. Otherwise the try already counts as a
        failure of the account and of the address."""
        key = account.lower()
        now = self._clock()
        with self._lock:
            wait = max(_backoff(self._accounts.get(key), free, now), self._ip_wait(ip, ip_limit, now))
            if wait:
                return Try(self, wait=wait)
            rec = self._accounts.setdefault(key, _Failures())
            before = rec.last
            rec.count += 1
            rec.last = now
            self._ips.setdefault(ip, _Failures()).times.append(now)
            return Try(self, key=key, rec=rec, ip=ip, at=now, before=before)

    def _ip_wait(self, ip: str, ip_limit: int, now: float) -> float:
        rec = self._ips.get(ip)
        if not rec:
            return 0.0
        rec.times = [t for t in rec.times if now - t < IP_WINDOW]
        return max(0.0, rec.times[0] + IP_WINDOW - now) if len(rec.times) >= ip_limit else 0.0

    def _settle(self, t: "Try", cleared: bool) -> None:
        with self._lock:
            times = self._ips.get(t.ip)
            if times is not None and t.at in times.times:
                times.times.remove(t.at)
            if cleared:  # a right password or token: the account's earlier failures go
                if self._accounts.get(t.key) is t.rec:
                    del self._accounts[t.key]
                return
            t.rec.count -= 1
            if t.rec.last == t.at:
                t.rec.last = t.before
            if t.rec.count <= 0 and self._accounts.get(t.key) is t.rec:
                del self._accounts[t.key]


class Try:
    """One sign-in try, counted as a failure from begin_login until settled otherwise. A wrong password or token needs
    nothing more."""

    def __init__(self, limiter: RateLimiter, *, wait: float = 0.0, key: str = "", rec: _Failures | None = None,
                 ip: str = "", at: float = 0.0, before: float = 0.0):
        self.wait = wait
        self._limiter, self.key, self.rec, self.ip, self.at, self.before = limiter, key, rec, ip, at, before
        self._open = wait == 0

    def succeeded(self) -> None:
        """It was right: this try is not a failure, and the account's earlier failures are forgotten. The address's
        cap keeps its earlier failures."""
        self._close(cleared=True)

    def not_counted(self) -> None:
        """It was neither right nor wrong (refused for another reason, or not checked): as if it never happened."""
        self._close(cleared=False)

    def _close(self, cleared: bool) -> None:
        if self._open:
            self._open = False
            self._limiter._settle(self, cleared)


def _backoff(rec: _Failures | None, free: int, now: float) -> float:
    """Past `free` failures, each further try waits 2, 4, 8 … s after the last failure, up to MAX_DELAY."""
    if rec is None or rec.count < free:
        return 0.0
    return max(0.0, rec.last + min(MAX_DELAY, 2.0 ** (rec.count - free + 1)) - now)


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))


limiter = RateLimiter()
