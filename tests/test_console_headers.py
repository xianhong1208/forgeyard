"""What the console's origin runs (1.4.6; FY-CSP-*): no Swagger UI page loading a script from a CDN, and a
Content-Security-Policy on every answer but the gateway's that allows only this origin's own code."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.gateway_helpers import api_client, new_key


def directives(header: str) -> dict[str, list[str]]:
    out = {}
    for part in header.split(";"):
        words = part.split()
        if words:
            out[words[0]] = words[1:]
    return out


def test_fy_csp_001_no_api_docs_page(client):
    """FY-CSP-001: GET /api/docs is a 404 (signed in or not) and no answer names the CDN its page loaded from; the
    schema is still at /api/openapi.json."""
    for c in (client, TestClient(client.app, base_url="http://localhost")):
        r = c.get("/api/docs")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
        assert "swagger" not in r.text.lower() and "cdn.jsdelivr" not in r.text
    assert client.get("/api/docs/oauth2-redirect").status_code == 404
    assert client.get("/api/openapi.json").json()["info"]["title"] == "Forgeyard"


@pytest.mark.parametrize("path", ["/api/auth/me", "/", "/machines", "/api/openapi.json", "/install.sh"])
def test_fy_csp_002_console_answers_allow_only_this_origin(owner, path):
    """FY-CSP-002: console and API answers carry a Content-Security-Policy: scripts, styles and requests from this
    origin only (default-src 'self', no 'unsafe-inline' or 'unsafe-eval', no other host), images and media also
    data: and blob:, fonts also data: (the build inlines small font files), no plugins, no <base>, no framing, forms
    to this origin."""
    r = owner.get(path)
    d = directives(r.headers["content-security-policy"])
    assert d["default-src"] == ["'self'"]
    assert "script-src" not in d and "style-src" not in d and "connect-src" not in d   # default-src: 'self'
    assert d["img-src"] == ["'self'", "data:", "blob:"] and d["media-src"] == ["'self'", "data:", "blob:"]
    assert d["font-src"] == ["'self'", "data:"]
    assert d["object-src"] == ["'none'"] and d["base-uri"] == ["'none'"] and d["frame-ancestors"] == ["'none'"]
    assert d["form-action"] == ["'self'"]
    assert not any("unsafe" in v or "://" in v or v == "*" for vals in d.values() for v in vals)


def test_fy_csp_003_the_gateway_answers_without_one(owner):
    """FY-CSP-003: the OpenAI-compatible gateway (programs, not browsers) answers without a Content-Security-Policy;
    its other security headers stay."""
    c = api_client(owner, new_key(owner, "k")["key"])
    r = c.get("/v1/models")
    assert r.status_code == 200 and "content-security-policy" not in r.headers
    assert r.headers["x-content-type-options"] == "nosniff"
