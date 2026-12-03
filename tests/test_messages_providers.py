"""Anthropic's Messages API to Anthropic providers (1.6.7, #378 plan item 4; forgeyard/gateway/messages.py; FY-MSG-017
and on): /v1/messages and /v1/messages/count_tokens reach a provider of kind `anthropic` at its own /v1/messages, with
the provider's key as x-api-key and the client's anthropic-version and anthropic-beta; never the client's key. The
same rules as a chat request to a provider: the key's cloud setting, local tiers first, no images to providers,
budgets and prices from Anthropic's usage (cache reads and writes), the request log, spilling between tiers, a
stream's usage. Other kinds of provider stay skipped.

The provider is tests/cloud_helpers.py's FakeCloud in the "anthropic" style, answering in the shapes of Anthropic's
"Messages" and "Streaming Messages" pages (plain, streamed with ping and cache tokens, errors, count_tokens). No real
Anthropic request is made."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from forgeyard.gateway import budgets, messages, pricing
from tests.cloud_helpers import MESSAGES_USAGE, FakeCloud, add_provider, cloud_key, model_id, set_tiers
from tests.gateway_helpers import api_client, new_key, set_state
from tests.test_cost import usage_of
from tests.test_messages import ASK, PNG_B64, anthropic_error, image, keyed, msg, row_of, sse, with_images
from tests.test_routing import mixed  # noqa: F401  (the fixture)

ANTH_KEY = "sk-ant-test-0123456789abcdef"
# micro-USD per million tokens: $3 in, $15 out, $0.30 cache reads, $3.75 cache writes
PRICES = {"price_input": 3_000_000, "price_output": 15_000_000, "price_cache_read": 300_000,
          "price_cache_write": 3_750_000}
# MESSAGES_USAGE at PRICES, in pico-USD: 9 uncached input, 5 cache reads, 3 cache writes, 7 output
ANSWER_PICOS = 9 * 3_000_000 + 5 * 300_000 + 3 * 3_750_000 + 7 * 15_000_000
PROMPT = 9 + 5 + 3          # Anthropic's input_tokens leaves the cache out; Forgeyard's prompt counts it


def anthropic(owner, name: str = "anthropic", **cloud) -> SimpleNamespace:
    fake = FakeCloud(name, key=ANTH_KEY, style="anthropic", **cloud)
    p = add_provider(owner, fake, name=name, kind="anthropic", models=(("claude-x", "openai-chat"),))
    pm = model_id(p, "claude-x")
    r = owner.patch(f"/api/provider-models/{pm}", json=PRICES)
    assert r.status_code == 200, r.text
    return SimpleNamespace(cloud=fake, pm=pm, provider=p)


@pytest.fixture()
def anth(mixed):  # noqa: F811
    """`mixed` (chat: tier 0 a llama.cpp deployment, a fallback key) with tier 1 its OpenAI provider and an Anthropic
    provider side by side."""
    a = anthropic(mixed.owner)
    set_tiers(mixed.owner, "chat", [[("local", mixed.dep)], [("provider", mixed.pm), ("provider", a.pm)]])
    mixed.anth, mixed.apm = a.cloud, a.pm
    yield mixed
    a.cloud.close()


def headers_of(seen: dict) -> dict:
    return {k.lower(): v for k, v in seen["headers"].items()}


def budget_of(c, name: str) -> dict:
    """The key's budget as GET /api/keys shows it: spent and reserved this month, in micro-USD."""
    return next(k["budget"] for k in c.get("/api/keys").json()["keys"] if k["name"] == name)


# ------------------------------------------------------------------ passing through
def test_fy_msg_017_a_message_spills_to_an_anthropic_provider(anth):
    """FY-MSG-017: with the local replica not ready, a fallback key's message goes to the Anthropic provider's own
    /v1/messages: the body as it came with only `model` replaced (top_k, an engine extra on chat, is Anthropic's own
    parameter here and is kept), the provider's key as x-api-key, the client's anthropic-version and anthropic-beta, no
    Authorization and nothing of the client's key. The answer comes back unchanged; the OpenAI provider beside it sees
    nothing. The request log row and usage count Anthropic's tokens with the cache (prompt 9 + 5 + 3) and the cost at
    the model's prices, computed, not estimated. Without the client's anthropic-version, 2023-06-01 is sent. A parameter
on the provider model's drop list is left out and named in X-Forgeyard-Dropped-Params."""
    c = keyed(anth.owner, anth.key, **{"anthropic-version": "2023-01-01", "anthropic-beta": "prompt-caching-2024-07-31"})
    set_state("chat", 0, "starting", "loading")
    r = msg(c, system="Be brief.", top_k=5)
    assert r.status_code == 200, r.text
    assert r.json() == {"id": "msg_01", "type": "message", "role": "assistant", "model": "claude-x",
                        "content": [{"type": "text", "text": "hello from anthropic"}], "stop_reason": "end_turn",
                        "stop_sequence": None, "usage": MESSAGES_USAGE}
    assert r.headers["x-forgeyard-target"] == "provider:anthropic/claude-x"
    assert r.headers["x-forgeyard-spilled"] == "unavailable"
    [seen] = anth.anth.posts()
    assert seen["path"] == "/v1/messages"
    assert seen["body"] == {"model": "claude-x", "max_tokens": 64, "messages": ASK, "system": "Be brief.", "top_k": 5}
    h = headers_of(seen)
    assert (h["x-api-key"], h["anthropic-version"], h["anthropic-beta"]) == \
        (ANTH_KEY, "2023-01-01", "prompt-caching-2024-07-31")
    assert "authorization" not in h and anth.key not in json.dumps(seen["headers"])
    assert anth.cloud.posts() == []
    row = row_of(anth.owner, r)
    assert (row["endpoint"], row["target"], row["tier"], row["stream"]) == ("messages", f"pm:{anth.apm}", 1, False)
    assert (row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"]) == (PROMPT, 7, 5)
    assert row["cost_micros"] == pricing.micros_of(ANSWER_PICOS)
    u = next(x for x in usage_of(anth.owner, "target")["rows"] if x["id"] == f"pm:{anth.apm}")
    assert (u["requests"], u["cost_estimated"], u["unpriced"]) == (1, 0, 0)

    r = msg(api_client(anth.owner, anth.key))      # Authorization: Bearer, no Anthropic headers
    assert r.status_code == 200, r.text
    h = headers_of(anth.anth.posts()[-1])
    assert h["anthropic-version"] == messages.VERSION == "2023-06-01" and "anthropic-beta" not in h
    assert "authorization" not in h and h["x-api-key"] == ANTH_KEY

    r = anth.owner.patch(f"/api/provider-models/{anth.apm}", json={"drop_params": ["temperature"]})
    assert r.status_code == 200, r.text
    r = msg(c, temperature=0.2, top_k=5)       # the provider model's own drop list still applies
    assert r.status_code == 200 and r.headers["x-forgeyard-dropped-params"] == "temperature", r.text
    assert anth.anth.posts()[-1]["body"] == {"model": "claude-x", "max_tokens": 64, "messages": ASK, "top_k": 5}


def test_fy_msg_018_a_stream_from_anthropic_passes_through_and_counts(anth):
    """FY-MSG-018: a streamed message to the provider passes event by event (ping included, nothing added); its tokens
    are message_start's input with the cache reads and writes and message_delta's output tokens. The provider gets
    `stream: true` and no stream_options."""
    set_state("chat", 0, "starting", "loading")
    r = msg(keyed(anth.owner, anth.key), stream=True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), r.text
    evs = sse(r.text)
    assert [n for n, _ in evs] == ["message_start", "content_block_start", "ping", "content_block_delta",
                                   "content_block_delta", "content_block_delta", "content_block_stop", "message_delta",
                                   "message_stop"]
    assert "".join(d["delta"]["text"] for n, d in evs if n == "content_block_delta") == "c0 c1 c2 "
    assert evs[0][1]["message"]["usage"] == {"input_tokens": 9, "cache_creation_input_tokens": 3,
                                              "cache_read_input_tokens": 5, "output_tokens": 1}
    assert anth.anth.posts()[-1]["body"] == {"model": "claude-x", "max_tokens": 64, "messages": ASK, "stream": True}
    row = row_of(anth.owner, r)
    assert (row["stream"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"], row["target"]) == \
        (True, PROMPT, 7, 5, f"pm:{anth.apm}")
    assert row["cost_micros"] == pricing.micros_of(ANSWER_PICOS)


# ------------------------------------------------------------------ which targets
def test_fy_msg_019_the_keys_cloud_setting_and_local_tiers_first(anth):
    """FY-MSG-019: a key with cloud off, or a request with X-Forgeyard-Local-Only, never reaches the provider (503 with
    the local reason); a fallback key goes local while the replica is ready, also when the Anthropic provider is tier 0
    (local tiers first); a model only the Anthropic provider serves is not found for a fallback key and served for an
    `on` key; a provider inside your network that is not Anthropic does not count as a local tier for these paths."""
    off = keyed(anth.owner, new_key(anth.owner, "plain")["key"])
    assert msg(off).headers["x-forgeyard-target"].startswith("local:chat#")
    set_state("chat", 0, "starting", "loading")
    r = msg(off)
    assert r.status_code == 503 and anthropic_error(r)["code"] == "no_ready_replica", r.text
    r = msg(keyed(anth.owner, anth.key, **{"x-forgeyard-local-only": "1"}))
    assert r.status_code == 503 and anthropic_error(r)["code"] == "no_ready_replica", r.text
    assert anth.anth.posts() == []

    set_state("chat", 0, "healthy")
    set_tiers(anth.owner, "chat", [[("provider", anth.apm)], [("local", anth.dep)]])
    r = msg(keyed(anth.owner, anth.key))
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:chat#"), r.text
    assert anth.anth.posts() == []

    r = anth.owner.post("/api/routes", json={"served_name": "claude", "api": "openai-chat",
                                             "targets": [{"kind": "provider", "provider_model_id": anth.apm}]})
    assert r.status_code == 201, r.text
    r = msg(keyed(anth.owner, anth.key), model="claude")
    assert r.status_code == 404 and anthropic_error(r)["code"] == "model_not_found"
    on = keyed(anth.owner, cloud_key(anth.owner, "on-key", "on"))
    for path in ("/v1/messages", "/v1/messages/count_tokens"):
        r = msg(on, model="claude", path=path)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:anthropic/claude-x", r.text
    assert [p["path"] for p in anth.anth.posts()] == ["/v1/messages", "/v1/messages/count_tokens"]

    own = FakeCloud("own")
    try:
        p = add_provider(anth.owner, own, name="inhouse", kind="openai_compatible", external=False,
                         allow_http=True)
        r = anth.owner.post("/api/routes", json={"served_name": "house", "api": "openai-chat", "targets": [
            {"tier": 0, "kind": "provider", "provider_model_id": model_id(p, "gpt-mini")},
            {"tier": 1, "kind": "provider", "provider_model_id": anth.apm}]})
        assert r.status_code == 201, r.text
        r = msg(keyed(anth.owner, anth.key), model="house")
        assert r.status_code == 503 and anthropic_error(r)["code"] == "no_target", r.text
        assert own.posts() == [] and len(anth.anth.posts()) == 2
        r = anth.api.post("/v1/chat/completions", json={"model": "house", "messages": ASK})
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:inhouse/gpt-mini"
    finally:
        own.close()


def test_fy_msg_020_images_never_go_to_a_provider(anth):
    """FY-MSG-020: a message with an image block is never sent to a provider, as a chat request with an image is not:
    to a model only the Anthropic provider serves it is 400 media_local_only, like the same chat request; on the mixed
    route with the replica down it is not spilled. The provider sees nothing."""
    r = anth.owner.post("/api/routes", json={"served_name": "claude", "api": "openai-chat",
                                             "targets": [{"kind": "provider", "provider_model_id": anth.apm}]})
    assert r.status_code == 201, r.text
    on = keyed(anth.owner, cloud_key(anth.owner, "on-key", "on"))
    b64 = image({"type": "base64", "media_type": "image/png", "data": PNG_B64})
    r = msg(on, model="claude", messages=with_images(b64))
    assert r.status_code == 400 and anthropic_error(r)["code"] == "media_local_only", r.text
    chat = api_client(anth.owner, cloud_key(anth.owner, "on-chat", "on")).post("/v1/chat/completions", json={
        "model": "claude", "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + PNG_B64}}]}]})
    assert chat.status_code == 400 and chat.json()["error"]["code"] == "media_local_only"
    set_state("chat", 0, "starting", "loading")
    r = msg(keyed(anth.owner, anth.key), messages=with_images(b64))
    assert r.status_code == 400 and anth.anth.posts() == [], r.text
    assert msg(keyed(anth.owner, anth.key)).headers["x-forgeyard-target"] == "provider:anthropic/claude-x"


# ------------------------------------------------------------------ budgets, count_tokens
def test_fy_msg_021_count_tokens_at_anthropic_is_free_and_needs_no_budget(anth):
    """FY-MSG-021: count_tokens to the provider reaches its /v1/messages/count_tokens and its answer comes back; it
    reserves nothing, so a key whose budget cannot cover a message still counts tokens, and it costs 0 (not an unknown
    cost). A message with that key is 402 budget_exhausted in Anthropic's shape (billing_error) and never reaches the
    provider."""
    k = cloud_key(anth.owner, "tight", "fallback", budget_micros=1)
    c = keyed(anth.owner, k)
    set_state("chat", 0, "starting", "loading")
    r = msg(c, path="/v1/messages/count_tokens", system="Be brief.")
    assert r.status_code == 200 and r.json() == {"input_tokens": 14}, r.text
    assert r.headers["x-forgeyard-target"] == "provider:anthropic/claude-x"
    [seen] = anth.anth.posts()
    assert seen["path"] == "/v1/messages/count_tokens"
    assert seen["body"] == {"model": "claude-x", "messages": ASK, "system": "Be brief."}
    row = row_of(anth.owner, r)
    assert (row["endpoint"], row["prompt_tokens"], row["completion_tokens"], row["cost_micros"]) == \
        ("messages/count_tokens", 0, 0, 0)
    u = next(x for x in usage_of(anth.owner, "target")["rows"] if x["id"] == f"pm:{anth.apm}")
    assert (u["requests"], u["unpriced"], u["cost_micros"]) == (1, 0, 0)
    assert (budget_of(anth.owner, "tight")["spent_micros"], budget_of(anth.owner, "tight")["reserved_micros"]) == (0, 0)
    r = msg(c)
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["code"]) == (402, "billing_error", "budget_exhausted"), r.text
    assert len(anth.anth.posts()) == 1


def test_fy_msg_022_a_message_settles_its_budget_at_anthropics_cost(anth):
    """FY-MSG-022: a message to the provider is reserved against the key's budget and settled at the cost of
    Anthropic's usage (cache reads and writes at their prices); the estimate behind the reservation counts the `system`
    prompt, so a long one is refused by a budget that a short one fits."""
    k = cloud_key(anth.owner, "budgeted", "fallback", budget_micros=10_000)
    set_state("chat", 0, "starting", "loading")
    assert msg(keyed(anth.owner, k)).status_code == 200
    spent = budget_of(anth.owner, "budgeted")
    assert (spent["spent_micros"], spent["reserved_micros"]) == (pricing.micros_of(ANSWER_PICOS), 0)

    body = {"messages": ASK}
    long = {**body, "system": "x" * 30_000}
    assert budgets.prompt_tokens(long) == budgets.prompt_tokens(body) + -(-len(json.dumps("x" * 30_000)) // 3)
    prices = pricing.Prices(input=3_000_000, output=15_000_000)
    short_need = budgets.estimate(body, 64, "messages", prices, 4096)
    long_need = budgets.estimate(long, 64, "messages", prices, 4096)
    k2 = cloud_key(anth.owner, "small", "fallback", budget_micros=pricing.micros_of(short_need) + 1)
    assert pricing.micros_of(long_need) > pricing.micros_of(short_need) + 1
    c = keyed(anth.owner, k2)
    r = msg(c, system="x" * 30_000)
    assert r.status_code == 402 and anthropic_error(r)["code"] == "budget_exhausted", r.text
    assert msg(c).status_code == 200


# ------------------------------------------------------------------ errors, spilling
def test_fy_msg_023_anthropic_errors_and_spilling_between_tiers(anth):
    """FY-MSG-023: an Anthropic provider that answers 529 (overloaded) is cooled down and the message spills to the
    next tier's Anthropic provider; a 400 from Anthropic comes back as 400 invalid_request_error with its message and
    is not sent elsewhere; when every provider is overloaded the answer is 502 api_error provider_error; a provider
    that refuses Forgeyard's key is 502 provider_auth_failed, never a 401 the client would blame on its own key."""
    b = anthropic(anth.owner, "anthropic-b")
    try:
        set_tiers(anth.owner, "chat", [[("local", anth.dep)], [("provider", anth.apm)], [("provider", b.pm)]])
        set_state("chat", 0, "starting", "loading")
        c = keyed(anth.owner, anth.key)
        anth.anth.statuses = [529]
        r = msg(c)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:anthropic-b/claude-x", r.text
        assert len(anth.anth.posts()) == 1 and len(b.cloud.posts()) == 1
        assert row_of(anth.owner, r)["tier"] == 2
        b.cloud.status = 400
        b.cloud.error_message = "max_tokens: field required"
        anth.anth.status = 529
        r = msg(c)
        e = anthropic_error(r)
        assert (r.status_code, e["type"]) == (400, "invalid_request_error"), r.text
        assert "max_tokens: field required" in e["message"]
        b.cloud.status = 529
        r = msg(c)
        e = anthropic_error(r)
        assert (r.status_code, e["type"], e["code"]) == (502, "api_error", "provider_error"), r.text
        b.cloud.status = None
        b.cloud.key = "sk-ant-other-key-000000000"
        r = msg(c)
        e = anthropic_error(r)
        assert (r.status_code, e["code"]) == (502, "provider_auth_failed"), r.text
    finally:
        b.cloud.close()


def test_fy_msg_024_only_anthropic_providers_take_messages(anth):
    """FY-MSG-024: a model only an OpenAI provider serves is still 400 endpoint_local_only, and the message says that
    these paths reach local deployments and Anthropic providers; a route with an OpenAI and an Anthropic provider in
    one tier sends messages to the Anthropic one only (chat requests to either)."""
    r = anth.owner.post("/api/routes", json={"served_name": "gpt", "api": "openai-chat",
                                             "targets": [{"kind": "provider", "provider_model_id": anth.pm}]})
    assert r.status_code == 201, r.text
    on = keyed(anth.owner, cloud_key(anth.owner, "on-key", "on"))
    r = msg(on, model="gpt")
    e = anthropic_error(r)
    assert r.status_code == 400 and e["code"] == "endpoint_local_only", r.text
    assert "local deployments and Anthropic providers" in e["message"]
    set_state("chat", 0, "starting", "loading")
    for _ in range(6):
        r = msg(on)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:anthropic/claude-x"
    assert [p for p in anth.cloud.posts() if "messages" in p["path"]] == []


def test_fy_msg_025_the_headers_sent_to_anthropic():
    """FY-MSG-025: the headers for Anthropic are the provider's extra headers, the client's anthropic-version (else
    2023-06-01), anthropic-beta as the provider's values plus the client's (each once), and the provider key as
    x-api-key; the client's x-api-key, Authorization and cookies are not among them."""
    given = Headers(raw=[(b"x-api-key", b"fyk_client"), (b"authorization", b"Bearer fyk_client"),
                         (b"cookie", b"fy_session=1"), (b"anthropic-beta", b"b, c"), (b"anthropic-beta", b"d"),
                         (b"anthropic-version", b"2023-01-01")])
    out = messages.provider_headers(given, {"Anthropic-Beta": "a,b", "X-Team": "ml"}, ANTH_KEY)
    assert out == {"X-Team": "ml", "anthropic-beta": "a,b,c,d", "anthropic-version": "2023-01-01",
                   "x-api-key": ANTH_KEY}
    out = messages.provider_headers(Headers(raw=[(b"x-api-key", b"fyk_client")]), {}, ANTH_KEY)
    assert out == {"anthropic-version": "2023-06-01", "x-api-key": ANTH_KEY}
