"""The built console's id (1.6.4, #191), for the "Forgeyard was updated" banner.

`npm run build` writes `<meta name="forgeyard-build" content="<id>">` into `forgeyard/static/index.html` (a small
Vite plugin in web/vite.config.ts): the first 12 hex characters of a SHA-256 over the built assets' names, which carry
content hashes, so any change to the console's code or styles gives another id. The console reads the id from the
page it loaded; the server reads it from the file and answers it as `build` in `GET /api/info`. A console whose id
differs from the server's shows the banner.

The file is read again only when its modification time or size changes, so a `static/` rebuilt under a running
server is seen at the next request. No file, or no id in it (a server without a built console, a build older than
1.6.4): None, and no banner.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Optional

META_RE = re.compile(r'<meta\s+name="forgeyard-build"\s+content="([0-9a-f]{12})"\s*/?>')
READ_AT_MOST = 65536        # the shell is about 1 kB; the meta sits in its head

_lock = threading.Lock()
_cache: dict[str, tuple[tuple[int, int], Optional[str]]] = {}


def build_id(index: Path) -> Optional[str]:
    """The build id written into `index` (the built index.html), or None."""
    try:
        st = index.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    key = str(index)
    with _lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
    try:
        with index.open("rb") as f:
            head = f.read(READ_AT_MOST).decode("utf-8", "replace")
    except OSError:
        return None
    m = META_RE.search(head)
    found = m.group(1) if m else None
    with _lock:
        _cache[key] = (stamp, found)
    return found


def reset() -> None:
    with _lock:
        _cache.clear()
