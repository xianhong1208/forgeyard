"""Several servers on one PostgreSQL database, for tests (1.8.2, #479; tests/test_live_alerts.py FY-LIVE-007).

The extension lets this server share its database (`several_servers`); a server started with FY_SHARE_FOLLOWER set
does no leader work (`leader`), so only the other one works alerts out."""

from __future__ import annotations

import os

from forgeyard import __version__


class ShareExtension:
    name = "share"
    version = "0.1.0"
    requires = __version__

    def register(self, reg) -> None:
        reg.several_servers(lambda: True)
        reg.leader(lambda name: not os.environ.get("FY_SHARE_FOLLOWER"))


def extension() -> ShareExtension:
    return ShareExtension()
