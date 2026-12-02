"""Just enough multipart/form-data for the gateway: read the plain fields of a transcription
request (`model`, `stream`) and send it on with `model` replaced, byte for byte otherwise (the
audio file is never decoded or copied into a temporary file)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]{1,200})"|([^;\s]{1,200}))', re.I)
_NAME_RE = re.compile(rb'\bname="([^"]*)"', re.I)
_FILENAME_RE = re.compile(rb'\bfilename="', re.I)


class MultipartError(ValueError):
    pass


@dataclass
class Part:
    head: bytes          # the part's header lines, as received
    name: str
    is_file: bool
    content: bytes


def boundary_of(content_type: str) -> bytes:
    m = _BOUNDARY_RE.search(content_type or "")
    if not m:
        raise MultipartError("multipart/form-data without a boundary")
    return (m.group(1) or m.group(2)).encode("latin-1")


def parse(body: bytes, content_type: str) -> tuple[bytes, list[Part]]:
    boundary = boundary_of(content_type)
    delim = b"\r\n--" + boundary
    data = b"\r\n" + body
    chunks = data.split(delim)
    if len(chunks) < 3:
        raise MultipartError("the multipart body has no parts")
    parts: list[Part] = []
    closed = False
    for chunk in chunks[1:]:
        if chunk.startswith(b"--"):
            closed = True
            break
        if not chunk.startswith(b"\r\n"):
            raise MultipartError("a malformed multipart delimiter")
        head, sep, content = chunk[2:].partition(b"\r\n\r\n")
        if not sep:
            raise MultipartError("a multipart part without headers")
        disposition = next((line for line in head.split(b"\r\n") if line.lower().startswith(b"content-disposition:")), b"")
        m = _NAME_RE.search(disposition)
        if not m:
            raise MultipartError("a multipart part without a name")
        parts.append(Part(head=head, name=m.group(1).decode("utf-8", "replace"),
                          is_file=bool(_FILENAME_RE.search(disposition)), content=content))
    if not closed:
        raise MultipartError("the multipart body is not closed")
    return boundary, parts


def field(parts: list[Part], name: str) -> Optional[str]:
    for p in parts:
        if p.name == name and not p.is_file:
            return p.content.decode("utf-8", "replace").strip()
    return None


def build(boundary: bytes, parts: list[Part], replace: Optional[dict[str, str]] = None) -> bytes:
    replace = replace or {}
    out = []
    for p in parts:
        content = replace[p.name].encode("utf-8") if p.name in replace and not p.is_file else p.content
        out.append(b"--" + boundary + b"\r\n" + p.head + b"\r\n\r\n" + content + b"\r\n")
    out.append(b"--" + boundary + b"--\r\n")
    return b"".join(out)


# ------------------------------------------------------------------ streaming (1.6.6, #192)
_FILENAME_VALUE_RE = re.compile(rb'\bfilename="([^"]*)"', re.I)
HEAD_MAX = 8192             # bytes of one part's header lines
PARTS_MAX = 16


class Stream:
    """multipart/form-data read as it arrives, for bodies too large to hold (a 200 MB batch file): `feed(chunk)` as
    the body comes in, `close()` at its end. Each part goes to the handler: `begin(name, filename)` (filename None for a
    plain field), `data(bytes)` any number of times, `end()`. Nothing is kept but the bytes that could still be the
    start of a delimiter. Raises MultipartError on a malformed body."""

    def __init__(self, content_type: str, handler):
        self.delim = b"\r\n--" + boundary_of(content_type)
        self.handler = handler
        self.buf = bytearray(b"\r\n")   # the first delimiter has no line break before it
        self.state = "preamble"         # preamble | head | body | after | done
        self.parts = 0

    def feed(self, chunk: bytes) -> None:
        self.buf += chunk
        while self._step():
            pass

    def _step(self) -> bool:
        """One step on the buffer; False once it needs more bytes."""
        if self.state in ("preamble", "body"):
            i = self.buf.find(self.delim)
            if i < 0:
                keep = len(self.delim) - 1
                if self.state == "body" and len(self.buf) > keep:
                    self.handler.data(bytes(self.buf[:-keep]))
                    del self.buf[:-keep]
                elif self.state == "preamble" and len(self.buf) > HEAD_MAX:
                    raise MultipartError("no multipart delimiter where the body starts")
                return False
            if self.state == "body":
                if i:
                    self.handler.data(bytes(self.buf[:i]))
                self.handler.end()
            del self.buf[:i + len(self.delim)]
            self.state = "after"
            return True
        if self.state == "after":
            if len(self.buf) < 2:
                return False
            two = bytes(self.buf[:2])
            del self.buf[:2]
            if two == b"--":
                self.state = "done"
                self.buf.clear()
                return False
            if two != b"\r\n":
                raise MultipartError("a malformed multipart delimiter")
            self.state = "head"
            return True
        if self.state == "head":
            i = self.buf.find(b"\r\n\r\n")
            if (i if i >= 0 else len(self.buf)) > HEAD_MAX:   # also while they still arrive: never held past 8 KiB
                raise MultipartError("a multipart part's headers are too long")
            if i < 0:
                return False
            head = bytes(self.buf[:i])
            del self.buf[:i + 4]
            self.parts += 1
            if self.parts > PARTS_MAX:
                raise MultipartError(f"more than {PARTS_MAX} multipart parts")
            disposition = next((line for line in head.split(b"\r\n")
                                if line.lower().startswith(b"content-disposition:")), b"")
            m = _NAME_RE.search(disposition)
            if not m:
                raise MultipartError("a multipart part without a name")
            f = _FILENAME_VALUE_RE.search(disposition)
            self.handler.begin(m.group(1).decode("utf-8", "replace"),
                               f.group(1).decode("utf-8", "replace") if f else None)
            self.state = "body"
            return True
        self.buf.clear()   # done: what follows the closing delimiter (the epilogue) is ignored, as RFC 2046 says
        return False

    def close(self) -> None:
        if self.state != "done":
            raise MultipartError("the multipart body is not closed")
