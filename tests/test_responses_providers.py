"""OpenAI's Responses API to OpenAI and Azure OpenAI providers (1.6.7, #378 plan item 6; forgeyard/gateway/responses.py;
FY-RSP-017 and on): POST /v1/responses reaches a provider of kind `openai` or `azure` at its own {base_url}/responses,
with `store: false`, the provider's key as the kind sends it (Bearer; Azure's `api-key`) and never the client's key.
The same rules as a chat request to a provider: the key's cloud setting, local tiers first, no images or files to
providers, budgets and prices from the Responses usage (cached and reasoning tokens), the request log, spilling
between tiers and cooldowns, a stream's usage from response.completed. Stateless as for local targets, built-in tools
refused for providers too; other kinds of provider stay skipped.

The providers are tests/cloud_helpers.py's FakeCloud in the "openai" and "azure" styles, answering in the shapes of
OpenAI's API reference ("Responses", "Streaming events"). No real OpenAI or Azure request is made."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from forgeyard.gateway import budgets, pricing
from tests.cloud_helpers import CLOUD_KEY, RESPONSES_USAGE, FakeCloud, add_provider, cloud_key, model_id, set_tiers
from tests.gateway_helpers import api_client, new_key, set_state
from tests.test_cost import usage_of
from tests.test_gateway import err
from tests.test_messages import row_of, sse
from tests.test_responses import PNG_URI, WEATHER, rsp
from tests.test_routing import mixed  # noqa: F401  (the fixture)

AZURE_KEY = "azure-test-key-0123456789abcdef"
# micro-USD per million tokens: $2 in, $8 out, $0.50 cached input
PRICES = {"price_input": 2_000_000, "price_output": 8_000_000, "price_cache_read": 500_000}
# RESPONSES_USAGE at PRICES, in pico-USD: 12 input of which 8 cached, 9 output (3 of them reasoning)
ANSWER_PICOS = (12 - 8) * 2_000_000 + 8 * 500_000 + 9 * 8_000_000
TEXT = "r0 r1 r2 "         # the stand-in's answer: its three deltas joined


def headers_of(seen: dict) -> dict:
    return {k.lower(): v for k, v in seen["headers"].items()}


def budget_of(c, name: str) -> dict:
    return next(k["budget"] for k in c.get("/api/keys").json()["keys"] if k["name"] == name)


def azure(owner, name: str = "azure") -> SimpleNamespace:
    fake = FakeCloud(name, key=AZURE_KEY, style="azure")
    p = add_provider(owner, fake, name=name, kind="azure", models=(("gpt-dep", "openai-chat"),))
    pm = model_id(p, "gpt-dep")
    assert owner.patch(f"/api/provider-models/{pm}", json=PRICES).status_code == 200
    return SimpleNamespace(cloud=fake, pm=pm, provider=p)


def provider_route(owner, name: str, pm: int) -> None:
    r = owner.post("/api/routes", json={"served_name": name, "api": "openai-chat",
                                        "targets": [{"kind": "provider", "provider_model_id": pm}]})
    assert r.status_code == 201, r.text


def responses_posts(cloud: FakeCloud) -> list[dict]:
    return cloud.posts("/responses")


@pytest.fixture()
def oa(mixed):  # noqa: F811
    """`mixed` (chat: tier 0 a llama.cpp deployment, tier 1 an OpenAI provider, a fallback key) with prices on the
    OpenAI provider's model."""
    r = mixed.owner.patch(f"/api/provider-models/{mixed.pm}", json=PRICES)
    assert r.status_code == 200, r.text
    yield mixed


# ------------------------------------------------------------------ passing through
def test_fy_rsp_017_a_response_spills_to_an_openai_provider(oa):
    """FY-RSP-017: with the local replica not ready, a fallback key's response goes to the OpenAI provider's own
    /v1/responses: the body as it came with `model` replaced, `store: false` (also when the client asked for true),
    engine extras left out and named in X-Forgeyard-Dropped-Params; the provider's key as Bearer and nothing of the
    client's key. The answer comes back unchanged. The request log row and usage count the Responses usage: 12 input
    tokens of which 8 cached, 9 output of which 3 reasoning, at the model's prices, computed, not estimated."""
    set_state("chat", 0, "starting", "loading")
    r = rsp(oa.api, instructions="Be brief.", store=True, top_k=5, temperature=0.2)
    assert r.status_code == 200, r.text
    assert r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini"
    assert r.headers["x-forgeyard-spilled"] == "unavailable"
    assert r.headers["x-forgeyard-dropped-params"] == "top_k"
    body = r.json()
    assert (body["object"], body["status"], body["usage"]) == ("response", "completed", RESPONSES_USAGE)
    assert body["output"][0]["content"][0]["text"] == TEXT
    [seen] = responses_posts(oa.cloud)
    assert seen["path"] == "/v1/responses"
    assert seen["body"] == {"model": "gpt-mini", "input": "hi", "instructions": "Be brief.", "store": False,
                            "temperature": 0.2}
    h = headers_of(seen)
    assert h["authorization"] == f"Bearer {CLOUD_KEY}" and "api-key" not in h
    assert oa.key not in json.dumps(seen["headers"])
    row = row_of(oa.owner, r)
    assert (row["endpoint"], row["target"], row["tier"], row["stream"]) == ("responses", f"pm:{oa.pm}", 1, False)
    assert (row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"], row["reasoning_tokens"]) == \
        (12, 9, 8, 3)
    assert row["cost_micros"] == pricing.micros_of(ANSWER_PICOS) == 84
    u = next(x for x in usage_of(oa.owner, "target")["rows"] if x["id"] == f"pm:{oa.pm}")
    assert (u["requests"], u["cost_estimated"], u["unpriced"]) == (1, 0, 0)


def test_fy_rsp_018_a_stream_from_openai_passes_through_and_counts(oa):
    """FY-RSP-018: a streamed response from the provider passes event by event (names, data and sequence numbers
    unchanged, nothing added); its tokens are response.completed's usage. The provider gets `stream: true`, `store:
    false` and no stream_options."""
    set_state("chat", 0, "starting", "loading")
    r = rsp(oa.api, stream=True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), r.text
    evs = sse(r.text)
    assert [n for n, _ in evs] == ["response.created", "response.in_progress", "response.output_item.added",
                                   "response.content_part.added", "response.output_text.delta",
                                   "response.output_text.delta", "response.output_text.delta",
                                   "response.output_text.done", "response.content_part.done",
                                   "response.output_item.done", "response.completed"]
    assert [d["sequence_number"] for _, d in evs] == list(range(11))
    assert "".join(d["delta"] for n, d in evs if n == "response.output_text.delta") == TEXT
    assert evs[-1][1]["response"]["usage"] == RESPONSES_USAGE
    assert responses_posts(oa.cloud)[-1]["body"] == {"model": "gpt-mini", "input": "hi", "stream": True,
                                                     "store": False}
    row = row_of(oa.owner, r)
    assert (row["stream"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"],
            row["reasoning_tokens"], row["target"]) == (True, 12, 9, 8, 3, f"pm:{oa.pm}")
    assert row["cost_micros"] == pricing.micros_of(ANSWER_PICOS)


def test_fy_rsp_019_azure_openai_takes_responses_with_its_api_key_header(oa):
    """FY-RSP-019: a model an Azure OpenAI provider serves takes /v1/responses at {base_url}/responses (the v1 API, no
    api-version), plain and streamed, with the provider's key as `api-key` and no Authorization; the Azure deployment's
    name as `model`, `store: false`. The request log counts the Responses usage."""
    a = azure(oa.owner)
    try:
        provider_route(oa.owner, "az", a.pm)
        on = api_client(oa.owner, cloud_key(oa.owner, "on-key", "on"))
        r = rsp(on, model="az")
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:azure/gpt-dep", r.text
        r2 = rsp(on, model="az", stream=True)
        assert r2.status_code == 200 and sse(r2.text)[-1][0] == "response.completed", r2.text
        seen = responses_posts(a.cloud)
        assert [s["path"] for s in seen] == ["/v1/responses", "/v1/responses"]
        assert [s["body"] for s in seen] == [{"model": "gpt-dep", "input": "hi", "store": False},
                                             {"model": "gpt-dep", "input": "hi", "stream": True, "store": False}]
        for s in seen:
            h = headers_of(s)
            assert h["api-key"] == AZURE_KEY and "authorization" not in h
            assert "fyk_" not in json.dumps(s["headers"])
        for resp in (r, r2):
            row = row_of(oa.owner, resp)
            assert (row["target"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"],
                    row["reasoning_tokens"], row["cost_micros"]) == (f"pm:{a.pm}", 12, 9, 8, 3, 84)
    finally:
        a.cloud.close()


# ------------------------------------------------------------------ which targets
def test_fy_rsp_020_the_keys_cloud_setting_and_local_tiers_first(oa):
    """FY-RSP-020: a key with cloud off, or a request with X-Forgeyard-Local-Only, never reaches the provider (503 with
    the local reason); a fallback key goes local while the replica is ready, also when the provider is tier 0 (local
    tiers first); a model only the OpenAI provider serves is not found for a fallback key and served for an `on` key;
    a route marked local-only answers cloud_only_model. A provider inside your network of another kind neither serves
    Responses nor counts as a local tier for it."""
    off = api_client(oa.owner, new_key(oa.owner, "plain")["key"])
    assert rsp(off).headers["x-forgeyard-target"].startswith("local:chat#")
    set_state("chat", 0, "starting", "loading")
    r = rsp(off)
    assert r.status_code == 503 and err(r)["code"] == "no_ready_replica", r.text
    r = oa.api.post("/v1/responses", json={"model": "chat", "input": "hi"}, headers={"X-Forgeyard-Local-Only": "1"})
    assert r.status_code == 503 and err(r)["code"] == "no_ready_replica", r.text
    assert responses_posts(oa.cloud) == []

    set_state("chat", 0, "healthy")
    set_tiers(oa.owner, "chat", [[("provider", oa.pm)], [("local", oa.dep)]])
    r = rsp(oa.api)
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:chat#"), r.text
    assert responses_posts(oa.cloud) == []

    provider_route(oa.owner, "gpt", oa.pm)
    r = rsp(oa.api, model="gpt")
    assert r.status_code == 404 and err(r)["code"] == "model_not_found"
    on = api_client(oa.owner, cloud_key(oa.owner, "on-key", "on"))
    r = rsp(on, model="gpt")
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
    assert len(responses_posts(oa.cloud)) == 1

    own = FakeCloud("own")
    try:
        p = add_provider(oa.owner, own, name="inhouse", kind="openai_compatible", external=False, allow_http=True)
        r = oa.owner.post("/api/routes", json={"served_name": "house", "api": "openai-chat", "targets": [
            {"tier": 0, "kind": "provider", "provider_model_id": model_id(p, "gpt-mini")},
            {"tier": 1, "kind": "provider", "provider_model_id": oa.pm}]})
        assert r.status_code == 201, r.text
        r = rsp(oa.api, model="house")
        assert r.status_code == 503 and err(r)["code"] == "no_target", r.text
        assert own.posts() == [] and len(responses_posts(oa.cloud)) == 1
        r = oa.api.post("/v1/chat/completions", json={"model": "house", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:inhouse/gpt-mini"
    finally:
        own.close()


def test_fy_rsp_021_images_and_files_never_go_to_a_provider(oa):
    """FY-RSP-021: a response with an input_image or input_file part is never sent to a provider, as a chat request
    with an image is not: to a model only the provider serves it is 400 media_local_only, like the same chat request;
    on the mixed route with the replica down it is not spilled. The provider sees nothing."""
    provider_route(oa.owner, "gpt", oa.pm)
    on = api_client(oa.owner, cloud_key(oa.owner, "on-key", "on"))
    image = [{"role": "user", "content": [{"type": "input_text", "text": "what is it?"},
                                          {"type": "input_image", "image_url": PNG_URI}]}]
    pdf = [{"role": "user", "content": [{"type": "input_file", "filename": "a.pdf",
                                         "file_data": "data:application/pdf;base64,JVBERi0xLjQK"}]}]
    for given in (image, pdf):
        r = rsp(on, model="gpt", input=given)
        assert r.status_code == 400 and err(r)["code"] == "media_local_only", r.text
    chat = on.post("/v1/chat/completions", json={"model": "gpt", "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": PNG_URI}}]}]})
    assert chat.status_code == 400 and chat.json()["error"]["code"] == "media_local_only"
    set_state("chat", 0, "starting", "loading")
    r = rsp(oa.api, input=image)
    assert r.status_code != 200 and responses_posts(oa.cloud) == [], r.text
    assert rsp(oa.api).headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini"


def test_fy_rsp_022_stateless_and_function_tools_only_at_a_provider(oa):
    """FY-RSP-022: to a model only the provider serves, previous_response_id, conversation, background and item
    references are 400 response_state_not_supported and built-in tools (web_search, file_search, code_interpreter) 400
    tool_type_not_supported, none of them sent; function tools reach the provider as they came. Retrieve, delete and
    cancel of a response stay 404 response_not_stored."""
    provider_route(oa.owner, "gpt", oa.pm)
    on = api_client(oa.owner, cloud_key(oa.owner, "on-key", "on"))
    for extra in ({"previous_response_id": "resp_1"}, {"conversation": "conv_1"}, {"background": True},
                  {"input": [{"type": "item_reference", "id": "msg_1"}]}):
        r = rsp(on, model="gpt", **extra)
        assert r.status_code == 400 and err(r)["code"] == "response_state_not_supported", (extra, r.text)
    for tool in ({"type": "web_search"}, {"type": "file_search", "vector_store_ids": ["vs_1"]},
                 {"type": "code_interpreter", "container": {"type": "auto"}}):
        r = rsp(on, model="gpt", tools=[tool])
        assert r.status_code == 400 and err(r)["code"] == "tool_type_not_supported", (tool, r.text)
    assert responses_posts(oa.cloud) == []
    r = rsp(on, model="gpt", tools=WEATHER)
    assert r.status_code == 200, r.text
    assert responses_posts(oa.cloud)[-1]["body"] == {"model": "gpt-mini", "input": "hi", "tools": WEATHER,
                                                     "store": False}
    for method, path in (("GET", "/v1/responses/resp_1"), ("DELETE", "/v1/responses/resp_1"),
                         ("POST", "/v1/responses/resp_1/cancel")):
        r = on.request(method, path)
        assert r.status_code == 404 and err(r)["code"] == "response_not_stored", (method, path, r.text)
    assert len(responses_posts(oa.cloud)) == 1


# ------------------------------------------------------------------ budgets
def test_fy_rsp_023_a_response_settles_its_budget_and_instructions_count(oa):
    """FY-RSP-023: a response to the provider is reserved against the key's budget and settled at the cost of its
    Responses usage (cached input at its price); the estimate behind the reservation counts `instructions` and
    `max_output_tokens`, so a long instructions text, or a large max_output_tokens, is refused by a budget that a
    short request fits (402 budget_exhausted, nothing sent)."""
    k = cloud_key(oa.owner, "budgeted", "fallback", budget_micros=10_000)
    set_state("chat", 0, "starting", "loading")
    assert rsp(api_client(oa.owner, k), max_output_tokens=64).status_code == 200
    spent = budget_of(oa.owner, "budgeted")
    assert (spent["spent_micros"], spent["reserved_micros"]) == (pricing.micros_of(ANSWER_PICOS), 0)

    body = {"model": "chat", "input": "hi"}
    long = {**body, "instructions": "x" * 30_000}
    assert budgets.prompt_tokens(long) == -(-(len('"hi"') + len(json.dumps("x" * 30_000))) // 3)   # 3 bytes a token
    prices = pricing.Prices(input=2_000_000, output=8_000_000)
    short_need = budgets.estimate(body, 64, "responses", prices, 4096)
    k2 = cloud_key(oa.owner, "small", "fallback", budget_micros=pricing.micros_of(short_need) + 1)
    c = api_client(oa.owner, k2)
    sent = len(responses_posts(oa.cloud))
    r = rsp(c, instructions="x" * 30_000, max_output_tokens=64)
    assert r.status_code == 402 and err(r)["code"] == "budget_exhausted", r.text
    r = rsp(c, max_output_tokens=100_000)
    assert r.status_code == 402 and err(r)["code"] == "budget_exhausted", r.text
    assert len(responses_posts(oa.cloud)) == sent
    assert rsp(c, max_output_tokens=64).status_code == 200


# ------------------------------------------------------------------ errors, spilling
def test_fy_rsp_024_provider_errors_cooldowns_and_spilling(oa):
    """FY-RSP-024: an OpenAI provider that answers 429 makes the response spill to the next tier's Azure
    provider; a 400 from the OpenAI provider comes back as 400 with its message and is not sent to the Azure one; when every provider
    fails with 500 the answer is 502 provider_error; a provider that refuses Forgeyard's key is 502
    provider_auth_failed, never a 401 the client would blame on its own key."""
    a = azure(oa.owner)
    try:
        set_tiers(oa.owner, "chat", [[("local", oa.dep)], [("provider", oa.pm)], [("provider", a.pm)]])
        set_state("chat", 0, "starting", "loading")
        oa.cloud.statuses = [429]
        r = rsp(oa.api)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:azure/gpt-dep", r.text
        assert len(responses_posts(oa.cloud)) == 1 and len(responses_posts(a.cloud)) == 1
        assert row_of(oa.owner, r)["tier"] == 2
        oa.cloud.status = 400
        oa.cloud.error_message = "Unsupported parameter: 'reasoning.effort'"
        sent = len(responses_posts(a.cloud))
        r = rsp(oa.api)
        assert r.status_code == 400 and "Unsupported parameter" in err(r)["message"], r.text
        assert len(responses_posts(a.cloud)) == sent
        oa.cloud.status = a.cloud.status = 500
        r = rsp(oa.api)
        assert r.status_code == 502 and err(r)["code"] == "provider_error", r.text
        assert len(responses_posts(a.cloud)) == sent + 1
        oa.cloud.status = 429
        a.cloud.status = None
        a.cloud.key = "another-key-000000000000"
        r = rsp(oa.api)
        assert r.status_code == 502 and err(r)["code"] == "provider_auth_failed", r.text
    finally:
        a.cloud.close()


def test_fy_rsp_025_only_openai_and_azure_providers_take_responses(oa):
    """FY-RSP-025: a model only an Anthropic, OpenRouter or other OpenAI-compatible provider serves is 400
    endpoint_local_only, whose message names the providers that do take /v1/responses; a route with an Anthropic and
    an OpenAI provider in one tier sends responses to the OpenAI one only (chat requests to either)."""
    on = api_client(oa.owner, cloud_key(oa.owner, "on-key", "on"))
    clouds = []
    try:
        for kind in ("anthropic", "openrouter", "openai_compatible", "gemini"):
            fake = FakeCloud(kind, style="anthropic" if kind == "anthropic" else "openai")
            clouds.append(fake)
            p = add_provider(oa.owner, fake, name=f"p-{kind}", kind=kind, allow_http=kind == "openai_compatible")
            provider_route(oa.owner, f"m-{kind}", model_id(p, "gpt-mini"))
            r = rsp(on, model=f"m-{kind}")
            e = err(r)
            assert r.status_code == 400 and e["code"] == "endpoint_local_only", (kind, r.text)
            assert "local deployments and OpenAI and Azure OpenAI providers" in e["message"]
            assert fake.posts() == []
        anth_pm = model_id(next(p for p in oa.owner.get("/api/providers").json()["providers"]
                                if p["name"] == "p-anthropic"), "gpt-mini")
        set_tiers(oa.owner, "chat", [[("local", oa.dep)], [("provider", oa.pm), ("provider", anth_pm)]])
        set_state("chat", 0, "starting", "loading")
        for _ in range(6):
            r = rsp(on)
            assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini", r.text
        assert clouds[0].posts() == []
    finally:
        for fake in clouds:
            fake.close()
