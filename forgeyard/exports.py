"""What an exporter reads (1.6.3, #40): the event format of the request log and the audit log, shared by every reader
(forgeyard/extensions.py, "Reading the logs").

**An event** is one row as JSON: `{"schema": 1, "stream": "requests" | "audit", "id": "<install id>:<stream>:<row id>",
"row": {...}}`, where `row` is what `requestlog.export_row` or `audit.export_row` gives (the same fields a download
has; nested, so a column can never clash with the event's own keys: the request log has a `stream` column). `id`
never changes, so a receiver drops a row it got twice by it (export is at least once). `schema` changes only with a
documented change of the format. Times are UTC, `YYYY-MM-DDTHH:MM:SS.ffffffZ`.

**The install id** is 32 random hex characters made the first time an event is built, kept as the server setting
`server.install_id`: two servers sending to one receiver never give two rows the same id. (A server restored from
another's backup has that server's install id.)
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import ServerSetting, as_utc, new_session

SCHEMA = 1
REQUESTS = "requests"
AUDIT = "audit"
INSTALL_KEY = "server.install_id"


@dataclass(frozen=True)
class Page:
    """What a `rows_after` answers: the events to send, in order; the `after_id` of the next call; and (the audit log)
    the ids below `cursor` not seen yet, to pass back as `recheck`."""
    rows: list[dict]
    cursor: int
    missing: tuple[int, ...] = ()


def stamp(at: Optional[datetime]) -> Optional[str]:
    """A time as UTC with microseconds and a Z, always the same length."""
    return None if at is None else as_utc(at).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _stored(db: DbSession) -> Optional[str]:
    row = db.get(ServerSetting, INSTALL_KEY)
    value = row.value.get("value") if row is not None and isinstance(row.value, dict) else None
    return value if isinstance(value, str) and value else None


def install_id(db: DbSession) -> str:
    """This server's install id, made (in a session of its own) the first time one is asked for."""
    found = _stored(db)
    if found:
        return found
    own = new_session()
    try:
        own.add(ServerSetting(key=INSTALL_KEY, value={"value": secrets.token_hex(16)}, updated_by="forgeyard"))
        own.commit()
    except IntegrityError:   # another reader made it first
        own.rollback()
    finally:
        own.close()
    own = new_session()
    try:
        return _stored(own)
    finally:
        own.close()


def event(install: str, stream: str, row: dict) -> dict:
    """One row (an export_row dict, with its `row_id`) as an export event."""
    return {"schema": SCHEMA, "stream": stream, "id": f"{install}:{stream}:{row['row_id']}", "row": row}
