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

SQLite: nothing here (a single file, a single server).

The lock needs one connection that stays the same server process on PostgreSQL's side: with a pooler in transaction
mode in front (PgBouncer `pool_mode = transaction`) the lock would stay on a pooled server connection that other
clients reuse. Point DATABASE_URL straight at PostgreSQL, or at a pooler in session mode (docs/guide/how-to.md,
"Run one server per database").
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from sqlalchemy import func, select

log = logging.getLogger("forgeyard")

# "Forgeyar" read as a big-endian 64-bit number: PostgreSQL's advisory lock keys are one bigint, shared by every
# client of the database, so the key is fixed and unlikely to be another application's.
KEY = int.from_bytes(b"Forgeyar", "big")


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


class ServerLock:
    def __init__(self) -> None:
        self._mutex = threading.Lock()
        self.conn = None
        self.shared: Optional[bool] = None

    def reset(self) -> None:
        self.release()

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
            self.conn, self.shared = conn, shared
            log.info("This server holds the database's server lock (%s).", "shared" if shared else "alone")

    def release(self) -> None:
        """Give the lock back (the server stops): closing the connection ends its session, which drops the lock."""
        with self._mutex:
            conn, self.conn, self.shared = self.conn, None, None
        if conn is None:
            return
        try:
            conn.invalidate()   # never back into the pool with the lock: the session itself ends
        except Exception:
            log.exception("Closing the database's server lock connection failed")
        finally:
            conn.close()


lock = ServerLock()
