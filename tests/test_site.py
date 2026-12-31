"""The project website in site/ (#700): a static page with no build step (FY-SITE-*).

It must work wherever it is served (GitHub Pages, or any static folder under the console's CSP), so: every link inside
it resolves, every picture is there, both languages carry the same copy keys, nothing is loaded from another site, and
no inline script or style. The site needs no database: these run in the SQLite task only."""
from __future__ import annotations

import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.sqlite

SITE = Path(__file__).resolve().parent.parent / "site"
ALLOWED_HOSTS = {"github.com"}
# Terms that must never appear in the public repository (lab host names, LAN details, local paths), kept here only as
# SHA-256 of the lowercased term, so this list does not publish them; FY-SITE-005 hashes every window of each file.
PRIVATE_SHA256 = {
    5: {"34695f8ddf009662c4e1fd645532132777962bcbe2c460faf0e90cc32bc06e97",
        "8562297bb340013a3cc14abe0628d7fbd3cc8daae1e934b05883ec5f2288dcd9"},
    7: {"adab59f8884abe07748c53f9714db1f6af303578d14cc7324b97dbc2f08ca3f9",
        "c1f5297c76365dd045ba2b2d418bb5e49715102c6ab944d6c072f82857d47022",
        "ecd71870d1963316a97e3ac3408c9835ad8cf0f3c1bc703527c30265534f75ae"},
    9: {"149eee210043d8c531fde71aa4c33ab85caf0a761cefe2e5ba9137cc04f84c48"},
    11: {"bc28c14352bc0f6738b74eeea7e9b2cf5b7bf104fc56cd675c6d4ae6bc7844e3",
         "214938215500f379c27a4029e64c47100dd8d106b9554cfcbe6fa0714a8d6ddd"},
    12: {"5a0806e69932efdf1df2e779bccfd2653ad1ec09da265c1fc7d00d198d039025"},
}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids: set[str] = set()
        self.refs: list[tuple[str, str, str]] = []     # (tag, attribute, value)
        self.keys: set[str] = set()                    # data-i18n* keys used
        self.inline_scripts = 0
        self.style_attrs: list[str] = []
        self.style_tags = 0
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        for name in ("href", "src"):
            if a.get(name) is not None:
                self.refs.append((tag, name, a[name]))
        for name, value in attrs:
            if name.startswith("data-i18n") and value:
                self.keys.add(value)
            if name == "style":
                self.style_attrs.append(tag)
        if tag == "script":
            self._in_script = "src" not in a
        if tag == "style":
            self.style_tags += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_scripts += 1


def page() -> _Page:
    p = _Page()
    p.feed((SITE / "index.html").read_text(encoding="utf-8"))
    return p


def copy() -> dict:
    text = (SITE / "i18n.js").read_text(encoding="utf-8")
    body = text.rsplit("window.FY_SITE_I18N = ", 1)[1].strip().rstrip(";")
    return json.loads(body)


def css_urls() -> list[str]:
    return re.findall(r"url\(\s*['\"]?([^'\")]+)", (SITE / "site.css").read_text(encoding="utf-8"))


def external(url: str) -> bool:
    return urlparse(url).scheme in ("http", "https") or url.startswith("//")


def test_fy_site_001_every_internal_link_and_anchor_resolves():
    """FY-SITE-001: `#anchor` links point at an element with that id; relative links and scripts name files in site/
    (relative only, so the page works under any path, such as /site/ on a console preview)."""
    p = page()
    assert p.refs, "the page has no links"
    for tag, attr, value in p.refs:
        if external(value) or value.startswith(("data:", "mailto:")):
            continue
        assert not value.startswith("/"), f"<{tag} {attr}={value!r}>: use a relative path"
        path, _, frag = value.partition("#")
        if path:
            assert (SITE / path).is_file(), f"<{tag} {attr}={value!r}>: no such file in site/"
        if frag and not path:
            assert frag in p.ids, f"<{tag} {attr}={value!r}>: no element with id {frag!r}"


def test_fy_site_002_every_image_exists_and_the_folder_stays_small():
    """FY-SITE-002: every <img>, icon and CSS url() names a file in site/ (or is a data: URI), and the pictures stay
    under 3 MB together."""
    p = page()
    pics = [v for tag, attr, v in p.refs if tag == "img" or (tag == "link" and attr == "href")]
    pics += [u for u in css_urls() if not u.startswith("data:")]
    assert any(v.endswith(".webp") for v in pics), "no screenshot on the page"
    for value in pics:
        assert not external(value), value
        assert (SITE / value).is_file(), f"{value}: missing from site/"
    size = sum(f.stat().st_size for f in (SITE / "img").iterdir())
    assert size < 3 * 1024 * 1024, f"site/img is {size} bytes"


def test_fy_site_003_both_languages_have_the_same_keys_and_every_key_used_exists():
    """FY-SITE-003: en and zh-TW carry the same copy keys, none empty, and every data-i18n* key in the page is in
    both."""
    c = copy()
    assert set(c) == {"en", "zh-TW"}
    assert set(c["en"]) == set(c["zh-TW"]), set(c["en"]) ^ set(c["zh-TW"])
    assert all(v.strip() for lang in c.values() for v in lang.values())
    missing = page().keys - set(c["en"])
    assert not missing, f"keys used in index.html but not in i18n.js: {sorted(missing)}"


def test_fy_site_004_nothing_is_loaded_or_linked_outside_github():
    """FY-SITE-004: links, scripts, pictures and CSS urls are relative, data: or on github.com; no inline script or
    style (the page also runs under the console's CSP, default-src 'self')."""
    p = page()
    urls = [v for _, _, v in p.refs] + css_urls()
    urls += [v for lang in copy().values() for k, v in lang.items() if k.startswith("link.")]
    urls += re.findall(r"https?://[^\s'\"`)]+", (SITE / "site.js").read_text(encoding="utf-8"))
    for url in urls:
        if external(url):
            assert urlparse(url).hostname in ALLOWED_HOSTS, f"{url}: only {ALLOWED_HOSTS} may be linked"
    for tag, attr, value in p.refs:
        if tag in ("script", "img") or (tag == "link" and attr == "href" and not value.startswith("https://github.com")):
            assert not external(value), f"<{tag}> loads {value} from another site"
    assert p.inline_scripts == 0 and p.style_tags == 0 and p.style_attrs == [], \
        (p.inline_scripts, p.style_tags, p.style_attrs)


def test_fy_site_005_no_private_term_in_any_file():
    """FY-SITE-005: no file in site/ (text or picture bytes) contains a private term (hashed list above)."""
    files = [f for f in SITE.rglob("*") if f.is_file()]
    assert len(files) > 5
    for f in files:
        data = f.read_bytes().lower()
        for n, digests in PRIVATE_SHA256.items():
            for i in range(len(data) - n + 1):
                if hashlib.sha256(data[i:i + n]).hexdigest() in digests:
                    pytest.fail(f"{f.relative_to(SITE)}: a private term at byte {i}")
