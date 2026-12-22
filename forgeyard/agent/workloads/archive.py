"""1.7.1 (#468): which image an uploaded image file holds, proved by the agent itself, before the engine loads it.

A machine with `allowed_images` (forgeyard/workloads/imagerules.py) loads an uploaded file (an admin's upload, or a
copy from another machine) only when the image in it has a listed digest. The names inside an archive say nothing
(a file can call itself `docker.io/vllm/vllm-openai:v0.9.1` and hold anything), so only digests count, and only
digests the agent computed from the bytes it passed on:

- every regular file in the tar is hashed (sha256) as it streams through to `docker load` / `podman load`;
- `manifest.json` (Docker's format, also in Docker's OCI archives) names each image's config file: the hash of that
  file is the image's config digest, its Id in `docker images`;
- `index.json` (OCI) and the manifests and indexes under `blobs/sha256/` add the manifest and index digests (the
  repo digests a registry shows), each counted only when the blob's hash equals its name.

An image is proved by its config digest and by every verified manifest or index that leads to that config. The
archive is allowed when every image in it has a proved digest on the list.

The check needs the whole archive, and the engine must not load anything before it: the end-of-archive blocks of
the tar (and anything after them) are held back. Docker and Podman read the tar to its end before they load an
image; without its end the engine is stopped while it still waits for more (container.ContainerRuntime.load), and
nothing is loaded. An allowed archive gets its end and loads as before.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
from typing import BinaryIO, Optional

BLOCK = 512
# JSON members kept to read (manifest.json, index.json, configs and manifests): each at most this big, all together
# at most KEEP_TOTAL.
KEEP_MAX = 4 * 1024 * 1024
KEEP_TOTAL = 64 * 1024 * 1024
ZERO = bytes(BLOCK)


class ArchiveRefused(Exception):
    """The file holds an image whose digests are not on this machine's allowed_images (message safe to show)."""


def _name(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", "replace")


def _size(field: bytes) -> int:
    if field and field[0] & 0x80:  # base-256 (GNU), for members over 8 GiB
        n = int.from_bytes(field[1:], "big")
        return n
    text = field.split(b"\0", 1)[0].strip() or b"0"
    return int(text, 8)


def _clean(path: str) -> str:
    p = posixpath.normpath("/" + path).lstrip("/")
    return p


def _pax(data: bytes) -> dict:
    out, i = {}, 0
    while i < len(data):
        sp = data.find(b" ", i)
        if sp < 0:
            break
        try:
            n = int(data[i:sp])
        except ValueError:
            break
        if n <= 0:
            break
        rec = data[sp + 1:i + n - 1]
        key, _, value = rec.partition(b"=")
        out[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
        i += n
    return out


class Prover:
    """Passes a tar stream on to `out` while hashing it; `finish()` decides and sends the archive's end."""

    def __init__(self, out: BinaryIO):
        self.out = out
        self._sink: Optional[BinaryIO] = None  # where the parser's bytes go: `out` (a plain tar), or nowhere (gzip)
        self._start = b""
        self._gunzip = None
        self.hashes: dict[str, str] = {}
        self.kept: dict[str, bytes] = {}
        self._kept_total = 0
        self._buf = b""
        self._member: Optional[dict] = None   # the regular file being read: {name, left, pad, hash, keep}
        self._skip = 0                         # data (and padding) of a member that is not hashed
        self._meta: Optional[dict] = None      # a GNU long name or pax header being read: {kind, left, pad, data}
        self._next_name: Optional[str] = None
        self._next_size: Optional[int] = None
        self._ended = False
        self._held = b""                       # the end of the archive and what follows

    # ------------------------------------------------------------------ streaming
    def write(self, chunk: bytes) -> None:
        if self._sink is None and self._gunzip is None:
            self._start += chunk
            if len(self._start) < 6:
                return
            chunk, self._start = self._start, b""
            if chunk[:2] == b"\x1f\x8b":
                import zlib

                self._gunzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
            elif chunk[:3] == b"BZh" or chunk[:6] == b"\xfd7zXZ\x00" or chunk[:4] == b"\x28\xb5\x2f\xfd":
                raise ArchiveRefused("this machine checks the digests of an uploaded image file, which it can do for a "
                                     "plain or gzip-compressed file only: save the image without other compression")
            else:
                self._sink = self.out
        if self._gunzip is not None:
            self._write_gzip(chunk)
            return
        if self._ended:
            self._held += chunk
            return
        self._buf += chunk
        self._parse()

    def _write_gzip(self, chunk: bytes) -> None:
        """A gzip file goes on as it came; the tar inside is read from its decompressed bytes. A compressed chunk goes
        on only when everything it decompresses to was read and held no end of the archive: the chunk that holds the
        end, and every one after it, wait for the check (zlib gives out all it can decode from the bytes so far, as
        the engines' decoders do)."""
        if self._ended:
            self._held += chunk
            return
        import zlib

        data, rest = b"", chunk
        try:
            while rest:
                data += self._gunzip.decompress(rest)
                rest = self._gunzip.unused_data
                if self._gunzip.eof:
                    # Another gzip member follows (engines read them all, as `gzip -d` does): read it too.
                    self._gunzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
        except zlib.error as e:
            raise ArchiveRefused(f"the file is not a readable gzip stream: {e}") from None
        self._buf += data
        self._parse()
        if self._ended:
            self._held = chunk
            return
        self.out.write(chunk)

    def _send(self, data: bytes) -> None:
        if data and self._sink is not None:
            self._sink.write(data)

    def _parse(self) -> None:
        while self._buf and not self._ended:
            if self._member is not None:
                m = self._member
                if m["left"]:
                    take = self._buf[:m["left"]]
                    self._buf = self._buf[len(take):]
                    m["left"] -= len(take)
                    m["hash"].update(take)
                    if m["keep"] is not None:
                        m["keep"] += take
                    self._send(take)
                    continue
                if m["pad"]:
                    take = self._buf[:m["pad"]]
                    self._buf = self._buf[len(take):]
                    m["pad"] -= len(take)
                    self._send(take)
                    if m["pad"]:
                        continue
                self._close_member()
                continue
            if self._meta is not None:
                meta = self._meta
                take = self._buf[:meta["left"] + meta["pad"]]
                self._buf = self._buf[len(take):]
                data_part = take[:meta["left"]]
                meta["data"] += data_part
                meta["pad"] -= len(take) - len(data_part)
                meta["left"] -= len(data_part)
                self._send(take)
                if meta["left"] == 0 and meta["pad"] == 0:
                    self._close_meta()
                continue
            if self._skip:
                take = self._buf[:self._skip]
                self._buf = self._buf[len(take):]
                self._skip -= len(take)
                self._send(take)
                continue
            if len(self._buf) < BLOCK:
                return  # a header in two chunks
            header, self._buf = self._buf[:BLOCK], self._buf[BLOCK:]
            if header == ZERO:
                self._ended = True
                self._held = header + self._buf
                self._buf = b""
                return
            self._header(header)

    def _header(self, h: bytes) -> None:
        kind = h[156:157]
        size = self._next_size if self._next_size is not None else _size(h[124:136])
        pad = (-size) % BLOCK
        name = self._next_name
        if name is None:
            name = _name(h[0:100])
            prefix = _name(h[345:500]) if h[257:262] == b"ustar" else ""
            if prefix:
                name = f"{prefix}/{name}"
        self._send(h)
        if kind in (b"L", b"x"):
            self._meta = {"kind": kind, "left": size, "pad": pad, "data": b""}
            if size == 0:
                self._meta["pad"] = 0
                self._close_meta()
            return
        self._next_name = self._next_size = None
        if kind in (b"0", b"\0", b"7"):
            path = _clean(name)
            keep = b"" if size <= KEEP_MAX and self._kept_total + size <= KEEP_TOTAL and self._wanted(path) else None
            self._member = {"name": path, "left": size, "pad": pad, "hash": hashlib.sha256(), "keep": keep}
            if size == 0 and pad == 0:
                self._close_member()
            return
        self._skip = size + pad  # directories, links, a global pax header: passed on, not hashed

    @staticmethod
    def _wanted(path: str) -> bool:
        return path in ("manifest.json", "index.json") or path.endswith(".json") or path.startswith("blobs/sha256/")

    def _close_member(self) -> None:
        m, self._member = self._member, None
        assert m is not None
        self.hashes[m["name"]] = m["hash"].hexdigest()
        if m["keep"] is not None:
            self.kept[m["name"]] = m["keep"]
            self._kept_total += len(m["keep"])
        else:
            self.kept.pop(m["name"], None)

    def _close_meta(self) -> None:
        meta, self._meta = self._meta, None
        assert meta is not None
        if meta["kind"] == b"L":
            self._next_name = meta["data"].split(b"\0", 1)[0].decode("utf-8", "replace")
        else:
            fields = _pax(meta["data"])
            if "path" in fields:
                self._next_name = fields["path"]
            if "size" in fields:
                try:
                    self._next_size = int(fields["size"])
                except ValueError:
                    pass

    # ------------------------------------------------------------------ deciding
    def _json(self, path: str) -> Optional[dict]:
        data = self.kept.get(path)
        if data is None:
            return None
        try:
            value = json.loads(data)
        except ValueError:
            return None
        return value if isinstance(value, (dict, list)) else None

    def _blob(self, digest: str) -> Optional[dict]:
        """A blob under blobs/sha256/ whose hash is its name, read as JSON; else None."""
        if not isinstance(digest, str) or not digest.startswith("sha256:"):
            return None
        hexd = digest[7:]
        path = f"blobs/sha256/{hexd}"
        if self.hashes.get(path) != hexd:
            return None
        value = self._json(path)
        return value if isinstance(value, dict) else None

    def images(self) -> dict[str, set[str]]:
        """Each image in the archive (by its config digest) and every digest proved for it."""
        out: dict[str, set[str]] = {}
        manifest = self._json("manifest.json")
        for entry in manifest if isinstance(manifest, list) else []:
            config = entry.get("Config") if isinstance(entry, dict) else None
            if isinstance(config, str) and _clean(config) in self.hashes:
                d = "sha256:" + self.hashes[_clean(config)]
                out.setdefault(d, set()).add(d)

        def walk(digest: str, seen: frozenset) -> set[str]:
            """The configs a verified manifest or index leads to; each gets this digest too."""
            if digest in seen:
                return set()
            blob = self._blob(digest)
            if blob is None:
                return set()
            configs: set[str] = set()
            config = blob.get("config")
            if isinstance(config, dict) and isinstance(config.get("digest"), str):
                c = config["digest"]
                if self.hashes.get(f"blobs/sha256/{c[7:]}") == c[7:]:
                    configs.add(c)
            for child in blob.get("manifests") or [] if isinstance(blob.get("manifests"), list) else []:
                if isinstance(child, dict):
                    configs |= walk(str(child.get("digest")), seen | {digest})
            for c in configs:
                out.setdefault(c, {c}).add(digest)
            return configs

        index = self._json("index.json")
        for child in (index.get("manifests") or []) if isinstance(index, dict) else []:
            if isinstance(child, dict):
                walk(str(child.get("digest")), frozenset())
        return out

    def finish(self, allowed: set[str]) -> dict[str, set[str]]:
        """Every image proved and on the list: the archive's end goes on to the engine. Else ArchiveRefused, and the
        engine never gets the end."""
        if self._start:  # a file of fewer than 6 bytes
            raise ArchiveRefused("the file is too short to be an image archive")
        if self._gunzip is not None and not self._ended:
            self._buf += self._gunzip.flush()
            self._parse()
            self._held = b""  # what the parser held is decompressed: the compressed bytes all went on already
        if self._member is not None or self._meta is not None or self._skip or self._buf:
            raise ArchiveRefused("the file ends inside a member: it is not a whole image archive")
        found = self.images()
        if not found:
            raise ArchiveRefused("this machine loads only images with a digest its own settings list (allowed_images), "
                                 "and no image could be found in the file to check")
        refused = sorted(c for c, proved in found.items() if not proved & allowed)
        if refused:
            raise ArchiveRefused("this machine loads only images with a digest its own settings list "
                                 f"(allowed_images); the file holds {refused[0]}, which is not listed"
                                 + (f" (and {len(refused) - 1} more)" if len(refused) > 1 else ""))
        if self._held:
            self.out.write(self._held)  # the archive's end (the gzip stream's, for a gzip file)
        self._held = b""
        return found
