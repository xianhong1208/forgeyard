"""A model a key may not use answers as one that does not exist (1.7.1, #467; FY-GW-021..022): a key limited to some
models cannot tell which other models are deployed, on any /v1 route that takes a model. The request log still says
what happened."""

from __future__ import annotations

from tests.gateway_helpers import api_client, new_key
from tests.test_gateway import gw  # noqa: F401  (the fixture)
from tests.test_request_log import found_by, rows

HIDDEN = ("x-request-id", "date")   # differ per request, whatever the model
WAV = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00@\x1f\x00\x00\x80>\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00"
       b"\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _json(path: str, **body):
    return lambda c, m: c.post(path, json={"model": m, **body})


def _form(path: str, field: str, data: bytes, mime: str, **fields):
    return lambda c, m: c.post(path, data={"model": m, **fields}, files={field: ("in", data, mime)})


MSGS = [{"role": "user", "content": "hi"}]
IMAGE = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4DwAAAQEABRjYTgAAAABJRU5ErkJggg=="
# Every /v1 route that takes a model -> a request naming the model `m`.
ROUTES = {
    "chat/completions": _json("/v1/chat/completions", messages=MSGS),
    "completions": _json("/v1/completions", prompt="hi"),
    "embeddings": _json("/v1/embeddings", input="x"),
    "rerank": _json("/v1/rerank", query="q", documents=["a", "b"]),
    "score": _json("/v1/score", text_1="a", text_2="b"),
    "audio/transcriptions": _form("/v1/audio/transcriptions", "file", WAV, "audio/wav"),
    "audio/translations": _form("/v1/audio/translations", "file", WAV, "audio/wav"),
    "audio/speech": _json("/v1/audio/speech", input="hi", voice="alloy"),
    "audio/voices": lambda c, m: c.get("/v1/audio/voices", params={"model": m}),
    "images/generations": _json("/v1/images/generations", prompt="a cat"),
    "images/edits": _form("/v1/images/edits", "image", PNG, "image/png", prompt="a hat"),
    "vision/detect": _json("/v1/vision/detect", image=IMAGE),
    "vision/segment": _json("/v1/vision/segment", image=IMAGE),
    "vision/depth": _json("/v1/vision/depth", image=IMAGE),
    "vision/classify": _json("/v1/vision/classify", image=IMAGE),
    "classify": _json("/v1/classify", input="x", labels=["a", "b"]),
    "messages": _json("/v1/messages", max_tokens=8, messages=MSGS),
    "messages/count_tokens": _json("/v1/messages/count_tokens", messages=MSGS),
    "responses": _json("/v1/responses", input="hi"),
    "videos": _json("/v1/videos", prompt="a cat"),
    "models/{id}": lambda c, m: c.get(f"/v1/models/{m}"),
}


def _same(forbidden, unknown, name: str, ghost: str) -> None:
    """Status, headers and body byte for byte, the model's name aside (the two names have the same length)."""
    assert forbidden.status_code == unknown.status_code == 404
    assert forbidden.content.replace(name.encode(), b"MODEL") == unknown.content.replace(ghost.encode(), b"MODEL")
    strip = lambda r: sorted((k, v) for k, v in r.headers.items() if k not in HIDDEN)  # noqa: E731
    assert strip(forbidden) == strip(unknown)


def test_fy_gw_021_a_model_the_key_may_not_use_answers_as_an_unknown_one(gw):  # noqa: F811
    """FY-GW-021: a key limited to `rerank` gets, for the deployed models `chat`, `embed` and `asr` on every /v1 route
    that takes a model, exactly the answer it gets for a model that does not exist: 404 model_not_found, the same
    headers and the same body; nothing reaches an engine. /v1/models lists only `rerank`."""
    only = api_client(gw.owner, new_key(gw.owner, "rerank-only", models=["rerank"])["key"])
    assert [m["id"] for m in only.get("/v1/models").json()["data"]] == ["rerank"]
    for name in ("chat", "embed", "asr"):
        ghost = "z" * len(name)
        for route, send in ROUTES.items():
            forbidden, unknown = send(only, name), send(only, ghost)
            assert forbidden.status_code == 404, (route, name, forbidden.text)
            _same(forbidden, unknown, name, ghost)
            assert forbidden.json()["error"]["code"] == "model_not_found", (route, forbidden.text)
    assert gw.e1.posts() == gw.e2.posts() == gw.emb.posts() == []


def test_fy_gw_022_the_request_log_still_says_the_key_may_not_use_the_model(gw):  # noqa: F811
    """FY-GW-022: the answer hides it, the request log does not: a call to a model the key may not use is logged as
    model_not_allowed (with the deployment), on routes that log their own row (/v1/chat/completions, /v1/videos) and on one whose
    row the log takes from the answer (/v1/models/{id}); an unknown model stays model_not_found."""
    only = api_client(gw.owner, new_key(gw.owner, "rerank-only", models=["rerank"])["key"])
    ids = {what: send(only, m).headers["x-request-id"]
           for what, send, m in (("chat", ROUTES["chat/completions"], "chat"), ("model", ROUTES["models/{id}"], "embed"),
                                 ("video", ROUTES["videos"], "asr"), ("ghost", ROUTES["chat/completions"], "zzzz"))}
    rows(gw.owner)  # the queue written
    got = {what: found_by(gw.owner, rid).json()["request"] for what, rid in ids.items()}
    assert (got["chat"]["status"], got["chat"]["error_code"], got["chat"]["model"]) == (404, "model_not_allowed", "chat")
    assert got["chat"]["deployment"] is not None
    assert (got["model"]["status"], got["model"]["error_code"]) == (404, "model_not_allowed")
    assert (got["video"]["status"], got["video"]["error_code"]) == (404, "model_not_allowed")
    assert (got["ghost"]["status"], got["ghost"]["error_code"]) == (404, "model_not_found")
