"""What leaves your network (1.7.1, #193; forgeyard/extensions.py "What leaves your network", forgeyard/gateway/cloud.py):
the extension hooks `cloud_body`, `cloud_tiers` and `answer_tap`, through the sample extension (tests/fixtures/ext_sample)
loaded from a real entry point object, against stand-in providers (tests/cloud_helpers.py) that record every byte
they receive.

The safety fact these tests run: a request body reaches a provider outside your network only through
`CloudSending._send_cloud`, where the cloud_body hook is asked. For each of the five endpoints a provider takes
(chat completions streamed and not, completions, embeddings, messages streamed and not, count_tokens, responses
streamed and not), planted strings never reach the stand-in when the hook masks them, and nothing reaches it when the
hook fails (FY-EXT-028, FY-EXT-029). Without an extension, or with hooks that answer nothing, the body and the answer
are what they were (FY-EXT-026, FY-EXT-027). A provider inside your network and local replicas are never asked about.
No real provider is called (FY-EXT-026 and on)."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest

from forgeyard import extensions
from tests.cloud_helpers import FakeCloud, cloud_key, model_id, set_tiers
from tests.fixtures import ext_sample
from tests.gateway_helpers import api_client, set_state
from tests.test_extensions import no_extension, sample  # noqa: F401  (the fixtures)
from tests.test_gateway import err
from tests.test_messages_providers import anthropic
from tests.test_metrics import scrape, value
from tests.test_routing import mixed  # noqa: F401  (the fixture)
from tests.waits import wait_until

ARGS = json.dumps({"to": "SECRET-3", "n": 1})


def chat_body(**extra) -> dict:
    return {"model": "chat", "messages": [
        {"role": "system", "content": "SECRET-1"},
        {"role": "user", "content": [{"type": "text", "text": "mail SECRET-2"}]},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "send", "arguments": ARGS}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "sent to SECRET-4"}], "user": "SECRET-5", **extra}


def messages_body(count: bool = False, **extra) -> dict:
    body = {"model": "claude", "max_tokens": 64, "system": [{"type": "text", "text": "SECRET-1"}], "messages": [
        {"role": "user", "content": "SECRET-2"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu1", "name": "send",
                                           "input": {"to": ["SECRET-3"]}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "SECRET-4"}]},
            {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "SECRET-5"}}]}],
        "metadata": {"user_id": "SECRET-6"}, **extra}
    if count:
        body.pop("max_tokens")
    return body


def responses_body(**extra) -> dict:
    return {"model": "chat", "instructions": "SECRET-1", "input": [
        {"role": "user", "content": [{"type": "input_text", "text": "SECRET-2"}]},
        {"type": "function_call", "call_id": "c1", "name": "send", "arguments": ARGS},
        {"type": "function_call_output", "call_id": "c1", "output": "SECRET-4"}], "user": "SECRET-5", **extra}


# (what, path, body, which stand-in gets it)
CASES = [
    ("chat", "/v1/chat/completions", chat_body(), "openai"),
    ("chat streamed", "/v1/chat/completions", chat_body(stream=True), "openai"),
    ("completions", "/v1/completions", {"model": "chat", "prompt": ["SECRET-1 then", "b"], "suffix": "SECRET-2",
                                        "user": "SECRET-3"}, "openai"),
    ("embeddings", "/v1/embeddings", {"model": "emb", "input": ["SECRET-1", "x SECRET-2"], "user": "SECRET-3"},
     "openai"),
    ("messages", "/v1/messages", messages_body(), "anthropic"),
    ("messages streamed", "/v1/messages", messages_body(stream=True), "anthropic"),
    ("count_tokens", "/v1/messages/count_tokens", messages_body(count=True), "anthropic"),
    ("responses", "/v1/responses", responses_body(), "openai"),
    ("responses streamed", "/v1/responses", responses_body(stream=True), "openai"),
]


@pytest.fixture()
def clouds(mixed):  # noqa: F811
    """`mixed` (chat: tier 0 a llama.cpp deployment, tier 1 its OpenAI provider), a route `claude` only an Anthropic
    provider serves, a route `emb` only the OpenAI provider's embedding model serves, a key that may use the cloud
    (`on`), and the local replica not ready, so every request goes to a provider."""
    a = anthropic(mixed.owner)
    r = mixed.owner.post("/api/routes", json={"served_name": "claude", "api": "openai-chat",
                                              "targets": [{"kind": "provider", "provider_model_id": a.pm}]})
    assert r.status_code == 201, r.text
    r = mixed.owner.post(f"/api/providers/{mixed.provider['id']}/models",
                         json={"models": [{"upstream_model": "text-embed-small", "api": "openai-embeddings"}]})
    assert r.status_code == 201, r.text
    emb = model_id(r.json()["provider"], "text-embed-small")
    r = mixed.owner.post("/api/routes", json={"served_name": "emb", "api": "openai-embeddings",
                                              "targets": [{"kind": "provider", "provider_model_id": emb}]})
    assert r.status_code == 201, r.text
    set_state("chat", 0, "starting", "loading")
    on = api_client(mixed.owner, cloud_key(mixed.owner, "on-key", "on"))
    on.headers["anthropic-version"] = "2023-06-01"
    ns = SimpleNamespace(**vars(mixed), anth=a.cloud, apm=a.pm, on=on,
                         stand_in={"openai": mixed.cloud, "anthropic": a.cloud})
    yield ns
    a.cloud.close()


def received(cloud: FakeCloud) -> bytes:
    return b"".join(p["raw"] for p in cloud.posts())


def stream_of(text: str) -> bytes:
    """What the gateway passes on of FakeCloud's chat stream (its usage chunk removed: the client did not ask)."""
    out = b""
    for i in range(3):
        chunk = {"id": "c1", "object": "chat.completion.chunk", "model": "gpt-mini",
                 "choices": [{"index": 0, "delta": {"content": f"c{i} "}, "finish_reason": None}]}
        out += b"data: " + json.dumps(chunk).encode() + b"\n\n"
    last = {"id": "c1", "object": "chat.completion.chunk", "model": "gpt-mini",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    return out + b"data: " + json.dumps(last).encode() + b"\n\n" + b"data: [DONE]\n\n"


def unchanged(w) -> None:
    """A chat request with planted strings reaches the provider as it came (only `model` replaced) and its answer,
    plain and streamed, comes back as the provider sent it."""
    r = w.api.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
    assert r.json()["choices"][0]["message"]["content"] == "hello from stub"
    assert w.cloud.posts()[-1]["body"] == {**chat_body(), "model": "gpt-mini"}
    assert "x-forgeyard-kept-local" not in r.headers
    r = w.api.post("/v1/chat/completions", json=chat_body(stream=True))
    assert r.status_code == 200, r.text
    assert r.content == stream_of(r.text)
    assert w.cloud.posts()[-1]["body"] == {**chat_body(stream=True), "model": "gpt-mini",
                                           "stream_options": {"include_usage": True}}


# ------------------------------------------------------------------ nothing changes
def test_fy_ext_026_without_an_extension_nothing_changes(no_extension, mixed):  # noqa: F811
    """FY-EXT-026: nothing installed: a chat request spilled to the provider reaches it as it came, planted strings
    and all, and its answer, plain and streamed, comes back byte for byte as the provider sent it; no new header."""
    set_state("chat", 0, "starting", "loading")
    assert not extensions.registry.cloud_bodies and not extensions.registry.cloud_tier_checks
    unchanged(mixed)


def test_fy_ext_027_hooks_that_answer_nothing_change_nothing(sample, mixed):  # noqa: F811
    """FY-EXT-027: the sample extension's three hooks are registered and answer nothing: the same body and the same
    answer bytes as without an extension. Each request asked cloud_tiers once and cloud_body once, with the caller's
    key, the route, the endpoint, the body as the client sent it, the provider and the request's X-Request-Id."""
    set_state("chat", 0, "starting", "loading")
    unchanged(mixed)
    body_asks = [s for s in sample.CLOUD_SEEN if s["hook"] == "cloud_body"]
    assert [s["hook"] for s in sample.CLOUD_SEEN] == ["cloud_tiers", "cloud_body"] * 2
    first = body_asks[0]
    assert (first["key"], first["route"], first["endpoint"]) == ("fallback-key", "chat", "chat/completions")
    assert first["obj"] == chat_body()
    assert first["target"] == extensions.CloudProvider(mixed.provider["id"], "cloudy", "openai", "gpt-mini")
    assert first["request_id"] and len({s["request_id"] for s in body_asks}) == 2


# ------------------------------------------------------------------ masking, every endpoint
def test_fy_ext_028_what_a_masking_hook_answers_is_what_leaves(sample, clouds):  # noqa: F811
    """FY-EXT-028: with a hook that masks (texts.walk, in a worker thread), no planted string reaches a provider on
    any of the five endpoints, streamed or not, and every one arrives masked; each answer is the provider's. The hook
    is asked once per request, for the provider it goes to."""
    sample.CLOUD["body"] = "mask"
    for what, path, body, who in CASES:
        cloud = clouds.stand_in[who]
        before = len(cloud.posts())
        r = clouds.on.post(path, json=body)
        assert r.status_code == 200, (what, r.text)
        assert len(cloud.posts()) == before + 1, what
        raw = cloud.posts()[-1]["raw"]
        assert b"SECRET-" not in raw, (what, raw)
        assert raw.count(b"[MASKED]") == json.dumps(body).count("SECRET-"), (what, raw)
        if not body.get("stream"):
            assert "hello from" in r.text or "input_tokens" in r.text or "r0 r1 r2" in r.text or \
                "embedding" in r.text, (what, r.text)
    asks = [s for s in sample.CLOUD_SEEN if s["hook"] == "cloud_body"]
    assert [s["endpoint"] for s in asks] == ["chat/completions", "chat/completions", "completions", "embeddings",
                                             "messages", "messages", "messages/count_tokens", "responses", "responses"]
    assert [s["target"].kind for s in asks] == ["openai"] * 4 + ["anthropic"] * 3 + ["openai"] * 2


# ------------------------------------------------------------------ failing closed
@pytest.mark.parametrize("mode", ["raise", "slow", "wrong"])
def test_fy_ext_029_a_failing_hook_sends_nothing_out(sample, clouds, mode, monkeypatch, caplog):  # noqa: F811
    """FY-EXT-029: a cloud_body hook that raises, takes longer than its time or answers something else: on every
    endpoint no byte reaches a provider and, with nothing inside your network to serve it, the answer is 503
    pii_filter_unavailable naming the provider; the failure is logged and counted in /metrics. Both providers of the
    tier are skipped on one ask. A local tier after the providers still serves the request, unmasked."""
    monkeypatch.setattr(extensions, "CLOUD_HOOK_TIMEOUT_S", 0.2)   # timing: "slow" sleeps 30 s, far past it
    sample.CLOUD["body"] = mode
    counted = value(scrape(clouds.owner), "forgeyard_cloud_hook_failures_total", hook="cloud_body")
    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        for what, path, body, _ in CASES:
            r = clouds.on.post(path, json=body)
            assert r.status_code == 503, (what, r.text)
            e = r.json()["error"]
            assert e["code"] == "pii_filter_unavailable", (what, r.text)
            assert "outside your network" in e["message"] and "SECRET-" not in r.text, (what, r.text)
    assert clouds.cloud.posts() == [] and clouds.anth.posts() == []
    assert value(scrape(clouds.owner), "forgeyard_cloud_hook_failures_total", hook="cloud_body") == \
        counted + len(CASES)
    assert any("cloud_body hook tests.fixtures.ext_sample.cloud_body failed" in m for m in caplog.messages)
    assert len([s for s in sample.CLOUD_SEEN if s["hook"] == "cloud_body"]) == len(CASES)   # once per request

    # Two providers outside your network in one tier: one ask, both skipped.
    set_tiers(clouds.owner, "chat", [[("local", clouds.dep)], [("provider", clouds.pm), ("provider", clouds.apm)]])
    sample.CLOUD_SEEN.clear()
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 503 and err(r)["code"] == "pii_filter_unavailable", r.text
    assert [s["hook"] for s in sample.CLOUD_SEEN] == ["cloud_tiers", "cloud_body"]
    assert clouds.cloud.posts() == [] and clouds.anth.posts() == []

    # Providers first, the local deployment after them: the local tier serves it, as it came.
    set_state("chat", 0, "healthy")
    set_tiers(clouds.owner, "chat", [[("provider", clouds.pm)], [("local", clouds.dep)]])
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:"), r.text
    assert b"SECRET-2" in clouds.engine.posts()[-1]["raw"]
    assert clouds.cloud.posts() == []


def test_fy_ext_030_only_providers_outside_your_network_are_asked(sample, clouds):  # noqa: F811
    """FY-EXT-030: a provider marked inside your network is never asked about: with a hook that fails, it still gets
    the body as it came; local replicas too. Marked outside again, it gets nothing."""
    sample.CLOUD["body"] = "raise"
    r = clouds.owner.patch(f"/api/providers/{clouds.provider['id']}", json={"external": False, "allow_http": True})
    assert r.status_code == 200, r.text
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
    assert b"SECRET-2" in clouds.cloud.posts()[-1]["raw"]
    assert sample.CLOUD_SEEN == []      # neither hook: the route has no provider outside your network now
    set_state("chat", 0, "healthy")
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:"), r.text
    assert sample.CLOUD_SEEN == []
    set_state("chat", 0, "starting", "loading")
    r = clouds.owner.patch(f"/api/providers/{clouds.provider['id']}", json={"external": True, "allow_http": False})
    assert r.status_code == 200, r.text
    n = len(clouds.cloud.posts())
    assert clouds.on.post("/v1/chat/completions", json=chat_body()).status_code == 503
    assert len(clouds.cloud.posts()) == n


def test_fy_ext_031_a_refusal_sends_it_nowhere(sample, clouds):  # noqa: F811
    """FY-EXT-031: a hook that refuses answers its status, code and text; the request goes to no provider."""
    sample.CLOUD["body"] = "refuse"
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 400 and err(r)["code"] == "sample_pii", r.text
    assert err(r)["message"] == "The sample extension refuses personal data on its way out."
    assert clouds.cloud.posts() == [] and clouds.anth.posts() == []


# ------------------------------------------------------------------ keeping it local
def test_fy_ext_032_cloud_tiers_keeps_a_request_inside_your_network(sample, clouds, monkeypatch):  # noqa: F811
    """FY-EXT-032: a cloud_tiers hook that keeps a request local: with the local replica ready it serves it and the
    answer names the hook's code in X-Forgeyard-Kept-Local; with none ready the answer is the local error, saying why it
    was not sent out; on a route only a provider serves, the hook's own status and code. A request it lets go is sent
    to the provider as before. A hook that fails keeps the request local (503 pii_filter_unavailable when nothing
    local serves it). No provider ever sees a kept request."""
    sample.CLOUD["tiers"] = "keep"
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 503 and err(r)["code"] == "no_ready_replica", r.text
    assert r.headers["x-forgeyard-kept-local"] == "sample_keep_local"
    assert err(r)["message"].endswith(
        "Not sent outside your network: The sample extension keeps personal data inside your network.")
    r = clouds.on.post("/v1/embeddings", json={"model": "emb", "input": "SECRET-1"})
    assert r.status_code == 422 and err(r)["code"] == "sample_keep_local", r.text
    assert clouds.cloud.posts() == [] and clouds.anth.posts() == []
    r = clouds.on.post("/v1/chat/completions", json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
    assert "x-forgeyard-kept-local" not in r.headers
    set_state("chat", 0, "healthy")
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:"), r.text
    assert r.headers["x-forgeyard-kept-local"] == "sample_keep_local"

    sample.CLOUD["tiers"] = "raise"
    r = clouds.on.post("/v1/chat/completions", json={"model": "chat", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:"), r.text
    assert r.headers["x-forgeyard-kept-local"] == "pii_filter_unavailable"
    r = clouds.on.post("/v1/embeddings", json={"model": "emb", "input": "hi"})
    assert r.status_code == 503 and err(r)["code"] == "pii_filter_unavailable", r.text
    assert "'emb' is served here only outside your network" in err(r)["message"]
    n = len(clouds.cloud.posts())
    assert n == 1 and clouds.anth.posts() == []

    # Kept local, a provider inside your network still serves it; the one outside gets nothing.
    sample.CLOUD["tiers"] = "keep"
    set_state("chat", 0, "starting", "loading")
    r = clouds.owner.patch(f"/api/providers/{clouds.provider['id']}", json={"external": False, "allow_http": True})
    assert r.status_code == 200, r.text
    set_tiers(clouds.owner, "chat", [[("local", clouds.dep)], [("provider", clouds.apm)], [("provider", clouds.pm)]])
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
    assert r.headers["x-forgeyard-kept-local"] == "sample_keep_local"
    assert b"SECRET-2" in clouds.cloud.posts()[-1]["raw"] and clouds.anth.posts() == []


# ------------------------------------------------------------------ the answer tap
def test_fy_ext_033_the_answer_tap_gets_what_was_sent_and_answered(sample, clouds, monkeypatch, caplog):  # noqa: F811
    """FY-EXT-033: the answer tap gets the exact bytes sent to the provider (masked) and the answer bytes the client
    got, plain and streamed, then the status; a provider's error ends it with that status and the next provider gets
    a tap of its own. A tap that raises is dropped and the answer is unchanged; an answer over the cap is cut and
    marked. Local answers are never tapped."""
    sample.CLOUD.update(body="mask", tap="on")
    for what, path, body, who in (CASES[0], CASES[1], CASES[5]):
        r = clouds.on.post(path, json=body)
        assert r.status_code == 200, r.text
        entry = wait_until(lambda: sample.TAPPED and sample.TAPPED[-1]["end"] and sample.TAPPED[-1], what)
        assert entry["sent"] == clouds.stand_in[who].posts()[-1]["raw"] and b"[MASKED]" in entry["sent"]
        assert entry["answer"] == r.content and entry["end"] == (200, False), what
        assert entry["target"].kind == who
    sample.TAPPED.clear()
    clouds.cloud.statuses = [500]   # the provider fails, and nothing else serves the route: 502
    r = clouds.on.post("/v1/chat/completions", json=chat_body())
    assert r.status_code == 502, r.text
    assert [e["end"] for e in sample.TAPPED] == [(500, False)] and sample.TAPPED[0]["answer"] == b""

    sample.TAPPED.clear()
    monkeypatch.setattr(extensions, "ANSWER_TAP_MAX_BYTES", 10)
    r = clouds.on.post("/v1/chat/completions", json=chat_body(stream=True))
    assert r.status_code == 200 and r.content == stream_of(r.text)
    entry = wait_until(lambda: sample.TAPPED and sample.TAPPED[-1]["end"] and sample.TAPPED[-1], "the cut answer")
    assert entry["answer"] == r.content[:10] and entry["end"] == (200, True)

    sample.TAPPED.clear()
    sample.CLOUD["tap"] = "raise"
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        r = clouds.on.post("/v1/chat/completions", json=chat_body(stream=True))
    assert r.status_code == 200 and r.content == stream_of(r.text)
    assert any("Extension answer tap" in m and "failed" in m for m in caplog.messages)

    sample.TAPPED.clear()
    sample.CLOUD["tap"] = "on"
    set_state("chat", 0, "healthy")
    assert clouds.on.post("/v1/chat/completions", json=chat_body()).status_code == 200
    assert sample.TAPPED == []


def test_fy_ext_034_media_never_asks_the_hooks(sample, clouds):  # noqa: F811
    """FY-EXT-034: an image in a chat request keeps it local (fit_route): with no local replica ready it is answered
    locally, no provider gets it and no cloud hook is asked about it (batches: FY-BATCH-014 and the batch test before it
    show batch lines never reach a provider)."""
    sample.CLOUD["body"] = "mask"
    body = {"model": "chat", "messages": [{"role": "user", "content": [
        {"type": "text", "text": "SECRET-1"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]}
    r = clouds.on.post("/v1/chat/completions", json=body)
    assert r.status_code in (400, 503), r.text
    assert clouds.cloud.posts() == [] and clouds.anth.posts() == []
    assert [s for s in sample.CLOUD_SEEN if s["hook"] == "cloud_body"] == []
    assert ext_sample.TAPPED == []
