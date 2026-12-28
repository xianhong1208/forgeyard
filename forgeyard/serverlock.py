"""One server per PostgreSQL database, unless an extension shares it (1.8.0, #196).

Two community servers on one database would both place replicas, move them off offline machines and run every
scheduling loop: one card could go to two replicas. So a server on PostgreSQL holds a session-level advisory lock
(KEY) on a connection of its own from its start until it stops, and a second server that finds the lock taken
refuses to start. PostgreSQL drops the lock when that connection ends, so a server that was killed leaves nothing
behind: the next start takes the lock again.

An extension that runs several servers on one database (the leader, the placement lock and the startup offline
hooks, forgeyard/extensions.py) answers True to `several_servers`: this server then takes the same lock in shared
mode. Shared holders do not block each other, while a shared holder and a server that holds the lock alone
(one without that extension's answer) always refuse each other, whichever starts first.

A server keeps checking (#542): every CHECK_S its lock connection asks PostgreSQL whether this session still holds the
lock. A connection that ended while the server ran (PostgreSQL restarted, `idle_session_timeout`, the backend was
terminated, the network dropped) took the lock with it, and a second server could then start next to this one. So
the server takes the lock again, in the same mode, on a new connection (trying again every CHECK_S while the database
cannot be reached: nothing else works meanwhile either). When another server took the database in the meantime in a
way this one cannot share, this server stops (`stop_server`: the same shutdown as a stop asked for, after a log line
that says why) and `forgeyard serve` exits 2, so the server that holds the lock is the one that runs.

SQLite: nothing here (a single file, a single server).

The lock needs one connection that stays the same server process on PostgreSQL's side: with a pooler in transaction
mode in front (PgBouncer `pool_mode = transaction`) the lock would stay on a pooled server connection that other
clients reuse. Point DATABASE_URL straight at PostgreSQL, or at a pooler in session mode (docs/guide/how-to.md,
"Run one server per database").
"""

from __future__ import annotations

import logging
import os
import signal
import threading
from typing import Optional

from sqlalchemy import func, select, text

log = logging.getLogger("forgeyard")

# "Forgeyar" read as a big-endian 64-bit number: PostgreSQL's advisory lock keys are one bigint, shared by every
# client of the database, so the key is fixed and unlikely to be another application's.
KEY = int.from_bytes(b"Forgeyar", "big")
CHECK_S = 5.0   # how often a running server checks that its lock connection still holds the lock (#542)
# Does this session hold the lock? A bigint advisory key shows in pg_locks as classid (high half), objid (low half)
# and objsubid 1.
HELD_SQL = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted "
                "AND objsubid = 1 AND classid::bigint = :hi AND objid::bigint = :lo").bindparams(
    hi=KEY >> 32, lo=KEY & 0xFFFFFFFF)
# The lock connection is this server's own and holds nothing else.
UNLOCK_SQL = text("SELECT pg_advisory_unlock_all()")


class ServerRunning(Exception):
    """Another server holds this database: this one must not start."""


def alone_message() -> str:
    return ("Another Forgeyard server is running on this database. A community server runs alone on its database: "
            "stop the other server, or give this one its own database (DATABASE_URL). Several servers on one "
            "database need the enterprise edition with a high_availability licence (docs/guide/how-to.md, \"Run one "
            "server per database\").")


def shared_message() -> str:
    return ("A Forgeyard server that runs alone is already using this database (one without a high_availability "
            "licence). Stop it, or install the same licence on it, before starting this server next to it "
            "(docs/guide/how-to.md, \"Run one server per database\").")


def lost_message(shared: bool) -> str:
    return ("This server's database lock connection ended, and another Forgeyard server took the database before "
            "this server could take the lock again: this server stops, so two servers never place replicas on one "
            "database. " + (shared_message() if shared else alone_message()))


def stop_server() -> None:
    """Stop this server as a stop asked for does (uvicorn shuts down, the lifespan's shutdown runs)."""
    os.kill(os.getpid(), signal.SIGTERM)


class ServerLock:
    def __init__(self) -> None:
        self._mutex = threading.Lock()
        self.conn = None
        self.shared: Optional[bool] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._mode: Optional[bool] = None   # the mode to take the lock again in while it is gone (#542)
        self.lost = False                   # another server took the database: this server stops (#542)

    def reset(self) -> None:
        self.release()
        self.lost = False

    @property
    def held(self) -> bool:
        return self.conn is not None

    def claim(self) -> None:
        """Take the lock for this server, once (a second call while it is held does nothing). Raises ServerRunning
        when another server holds it in a way this one cannot share. Nothing on SQLite."""
        from forgeyard import extensions
        from forgeyard.db import get_engine

        with self._mutex:
            if self.conn is not None:
                return
            engine = get_engine()
            if engine.dialect.name != "postgresql":
                return
            shared = extensions.registry.shares_database()
            fn = func.pg_try_advisory_lock_shared if shared else func.pg_try_advisory_lock
            conn = engine.connect()
            try:
                got = bool(conn.execute(select(fn(KEY))).scalar())
                conn.commit()   # a session-level lock outlives the transaction; the connection stays idle, not open
            except BaseException:
                conn.close()
                raise
            if not got:
                conn.close()
                raise ServerRunning(shared_message() if shared else alone_message())
            self.conn, self.shared, self._mode = conn, shared, shared
            self._stop = threading.Event()
            log.info("This server holds the database's server lock (%s).", "shared" if shared else "alone")

    def watch(self) -> None:
        """Check the lock every CHECK_S from now until it is given back (#542; the app's start calls it). Nothing
        when no lock is held (SQLite)."""
        with self._mutex:
            if self.conn is None or self._thread is not None:
                return
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._stop,), name="forgeyard-serverlock",
                                            daemon=True)
            self._thread.start()

    def _run(self, stop: threading.Event) -> None:
        while not stop.wait(CHECK_S):
            try:
                if not self.check():
                    return
            except Exception:
                log.exception("Checking the database's server lock failed")

    def check(self) -> bool:
        """One check (#542): does the lock connection still hold the lock? When it does not, take the lock again in
        the same mode; when another server holds it in a way this one cannot share, stop this server. False once
        there is nothing more to check (given back, or this server stops)."""
        with self._mutex:
            if self._stop.is_set() or self._mode is None:
                return False
            if self.conn is not None:
                try:
                    held = bool(self.conn.execute(HELD_SQL).scalar())
                    self.conn.commit()
                except Exception as e:
                    held = False
                    log.warning("The connection that holds this server's database lock ended (%s): taking the lock "
                                "again.", type(e).__name__)
                else:
                    if held:
                        return True
                    log.warning("This server's database lock is no longer held by its connection: taking it again.")
                _close(self.conn)
                self.conn = None
            shared = self._mode
            try:
                from forgeyard.db import get_engine

                conn = get_engine().connect()
            except Exception as e:
                log.warning("The database cannot be reached to take this server's lock again (%s); trying again in "
                            "%s s.", type(e).__name__, CHECK_S)
                return True
            try:
                fn = func.pg_try_advisory_lock_shared if shared else func.pg_try_advisory_lock
                got = bool(conn.execute(select(fn(KEY))).scalar())
                conn.commit()
            except Exception as e:
                _close(conn)
                log.warning("Taking this server's database lock again failed (%s); trying again in %s s.",
                            type(e).__name__, CHECK_S)
                return True
            if got:
                self.conn = conn
                log.info("This server holds the database's server lock again (%s).", "shared" if shared else "alone")
                return True
            _close(conn)
            self.lost = True
            self._mode = None
        log.error("%s", lost_message(bool(shared)))
        stop_server()
        return False

    def release(self) -> None:
        """Give the lock back (the server stops): unlocked on its connection first, then the connection closed.

        Closing alone is not enough: the database ends the session a moment after the client hangs up, and until it
        has, the lock is still held. A server started in that moment (a restart) was refused as "another server is
        running" (2026-12-25: 6 of 900 tries on a busy PostgreSQL, none once unlocked first)."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=CHECK_S + 5)   # a check under way (one query) ends first
        with self._mutex:
            conn, self.conn, self.shared, self._mode = self.conn, None, None, None
        if conn is not None:
            try:
                conn.execute(UNLOCK_SQL)
                conn.commit()
            except Exception as e:   # the connection is already gone, and its session took the lock with it
                log.info("The database's server lock connection had already ended (%s).", type(e).__name__)
            _close(conn)


def _close(conn) -> None:
    try:
        conn.invalidate()   # never back into the pool with the lock: the session itself ends
    except Exception:
        log.exception("Closing the database's server lock connection failed")
    finally:
        try:
            conn.close()
        except Exception:
            log.exception("Closing the database's server lock connection failed")


lock = ServerLock()
