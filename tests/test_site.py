"""The project website in site/ (#700): a static page with no build step (FY-SITE-*).

It must work wherever it is served (GitHub Pages, or any static folder under the console's CSP), so: every link inside
it resolves, every picture is there, both languages carry the same copy keys, nothing is loaded from another site, and
no inline script or style. Its animations stop for people who ask for less motion. The site needs no database: these
run in the SQLite task only. (The scan for private terms runs in the release tools outside this repository: a list
here, even hashed, would publish it.)"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.sqlite

SITE = Path(__file__).resolve().parent.parent / "site"
ALLOWED_HOSTS = {"github.com"}
SVG_NS = "http://www.w3.org/2000/svg"   # a name, not a request: createElementNS and data: SVG icons use it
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
    for js in SITE.glob("*.js"):
        urls += [u for u in re.findall(r"https?://[^\s'\"`)]+", js.read_text(encoding="utf-8")) if u != SVG_NS]
    for url in urls:
        if external(url):
            assert urlparse(url).hostname in ALLOWED_HOSTS, f"{url}: only {ALLOWED_HOSTS} may be linked"
    for tag, attr, value in p.refs:
        if tag in ("script", "img") or (tag == "link" and attr == "href" and not value.startswith("https://github.com")):
            assert not external(value), f"<{tag}> loads {value} from another site"
    assert p.inline_scripts == 0 and p.style_tags == 0 and p.style_attrs == [], \
        (p.inline_scripts, p.style_tags, p.style_attrs)


def test_fy_site_005_no_preview_switches_left():
    """FY-SITE-005: the preview's hero picker (?hero=, its chip and the second hero) is gone from every file."""
    for f in SITE.rglob("*"):
        if f.suffix in (".html", ".css", ".js"):
            text = f.read_text(encoding="utf-8")
            for left in ("?hero", "hero=", "data-hero", "hero-chip", "hero-opt", "forgeyard.site.hero"):
                assert left not in text, f"{f.name}: {left!r} is still there"


def css_rules(text: str, media: str = "") -> list[tuple[str, str, str]]:
    """(media query, selector, declarations) for every rule; one level of @media, comments removed."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    out, i, start, depth = [], 0, 0, 0
    while i < len(text):
        if text[i] == "{":
            if depth == 0:
                prelude, body_start = text[start:i].strip(), i + 1
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                body = text[body_start:i]
                if prelude.startswith("@media"):
                    out += css_rules(body, prelude)
                elif not prelude.startswith("@keyframes"):
                    out.append((media, prelude, body))
                start = i + 1
        i += 1
    return out


def test_fy_site_006_every_animation_stops_with_reduced_motion():
    """FY-SITE-006: each CSS rule that starts an animation has its selector under `prefers-reduced-motion: reduce` with
    `animation: none` (or a global `*` rule does it), and the script that moves the pictures reads the same setting."""
    rules = css_rules((SITE / "site.css").read_text(encoding="utf-8"))
    animated = [sel for media, sel, body in rules
                if "reduce" not in media and re.search(r"(^|;)\s*animation\s*:(?!\s*none)", body)]
    assert animated, "no animated rule found: the check would pass for nothing"
    stopped = set()
    for media, sel, body in rules:
        if "prefers-reduced-motion: reduce" in media and re.search(r"animation\s*:\s*none", body):
            stopped |= {s.strip() for s in sel.split(",")}
    if "*" not in stopped:
        for sel in animated:
            for one in sel.split(","):
                assert one.strip() in stopped, f"{one.strip()!r} animates with reduced motion"
    # the clock that moves both pictures runs only without that setting (the browser check emulates it, out of repo)
    script = (SITE / "anim.js").read_text(encoding="utf-8")
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in script
    assert re.search(r"function running\(\) \{[^}]*!reduce\.matches", script), "the clock ignores reduced motion"
