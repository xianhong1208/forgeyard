"""Anthropic's Messages API at the gateway (1.6.7, #378; forgeyard/gateway/messages.py; FY-MSG-*): /v1/messages and
/v1/messages/count_tokens passed through to local replicas, the key as `x-api-key` on these paths only, errors in
Anthropic's shape with Forgeyard's code kept, usage from a plain answer and from message_start + message_delta in a
stream, count_tokens counted with 0 tokens, providers other than Anthropic never reached (Anthropic providers:
tests/test_messages_providers.py), tools and images only to deployments that take
them, the system prompt in the estimate, a sleeping model woken, batches refusing the endpoints.

The engines are tests/gateway_helpers.py's FakeEngine answering in vLLM 0.32's and llama.cpp 1.0.0's Messages shapes
(read from their source at v0.32.0 and b12359: vllm/entrypoints/anthropic/serving.py, tools/server/server-task.cpp)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from forgeyard.gateway.usage import recorder
from tests.cloud_helpers import FakeCloud, add_provider, cloud_key, deployment_id, model_id, set_tiers
from tests.gateway_helpers import api_client, new_key, set_state
from tests.test_gateway import gw  # noqa: F401  (the fixture)
from tests.test_metrics import scrape, value
from tests.test_multimodal import PNG, mm  # noqa: F401  (the fixture)
from tests.test_request_log import rows
from tests.test_routing import mixed  # noqa: F401  (the fixture)
from tests.test_tool_parsers import tl  # noqa: F401  (the fixture)

ASK = [{"role": "user", "content": "hi"}]
WEATHER = [{"name": "get_weather", "description": "The weather in a city",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}]
PNG_B64 = base64.b64encode(PNG).decode()


def keyed(owner, key: str, **headers):
    """A client sending the key as `x-api-key` only, as Anthropic's SDKs and Claude Code do."""
    c = api_client(owner)
    c.headers.update({"x-api-key": key, "anthropic-version": "2023-06-01", **headers})
    return c


def msg(c, model: str = "chat", path: str = "/v1/messages", **extra):
    body = {"model": model, "max_tokens": 64, "messages": ASK, **extra}
    if path.endswith("count_tokens"):
        body.pop("max_tokens")
    return c.post(path, json=body)


def anthropic_error(r) -> dict:
    """The error of an answer in Anthropic's shape: {"type": "error", "error": {"type", "message", "code", …}}."""
    body = r.json()
    assert set(body) == {"type", "error"} and body["type"] == "error", body
    assert {"type", "message", "code"} <= set(body["error"]), body
    return body["error"]


def sse(text: str) -> list[tuple[str, dict]]:
    """(event name, data) of each server-sent event."""
    out = []
    for block in text.split("\n\n"):
        lines = block.strip().splitlines()
        if not lines:
            continue
        name = next((ln[6:].strip() for ln in lines if ln.startswith("event:")), "")
        data = "".join(ln[5:].strip() for ln in lines if ln.startswith("data:"))
        out.append((name, json.loads(data)))
    return out


def row_of(owner, r) -> dict:
    rid = r.headers["x-request-id"]
    return next(x for x in rows(owner) if x["request_id"] == rid)


def engine_of(gw, r):  # noqa: F811
    return gw.e1 if r.headers["x-forgeyard-replica"] == "chat#0" else gw.e2


# ------------------------------------------------------------------ passing through
def test_fy_msg_001_a_message_reaches_a_replica_with_x_api_key(gw):  # noqa: F811
    """FY-MSG-001: POST /v1/messages with the key in x-api-key reaches /v1/messages of a replica with the replica's
    internal key (never the client's key or its Anthropic headers), the body as it came with only `model` replaced, and
    the answer comes back unchanged; Authorization: Bearer works too. The request log row says endpoint `messages`, the
    answer's tokens and not streamed; usage and /metrics count it (/metrics' counter belongs to the process, so the
    test checks how much it grew: requests of tests that ran before do not matter)."""
    counted = dict(endpoint="messages", model="chat", status="200", source="api", target="local")
    before = value(scrape(gw.owner), "forgeyard_gateway_requests_total", **counted)
    r = msg(keyed(gw.owner, gw.key), system="Be brief.", temperature=0.2)
    assert r.status_code == 200, r.text
    assert r.json() == {"id": "msg-1", "type": "message", "role": "assistant",
                        "content": [{"type": "text", "text": f"hello from {engine_of(gw, r).name}"}],
                        "model": "chat", "stop_reason": "end_turn", "stop_sequence": None,
                        "usage": {"input_tokens": 10, "output_tokens": 20}}
    [seen] = engine_of(gw, r).posts("/v1/messages")
    assert seen["auth"] == f"Bearer {engine_of(gw, r).secret}"
    assert gw.key not in json.dumps(seen["headers"]) and "anthropic-version" not in {k.lower() for k in seen["headers"]}
    assert seen["body"] == {"model": "chat", "max_tokens": 64, "messages": ASK, "system": "Be brief.", "temperature": 0.2}
    assert r.headers["x-forgeyard-target"].startswith("local:chat#")
    row = row_of(gw.owner, r)
    assert (row["endpoint"], row["status"], row["stream"], row["prompt_tokens"], row["completion_tokens"]) == \
        ("messages", 200, False, 10, 20)
    assert row["key"]["name"] == "laptop" and row["deployment"]["name"] == "chat"
    assert msg(gw.api).status_code == 200      # Authorization: Bearer
    recorder.flush()
    total = gw.owner.get("/api/usage?group=model").json()["total"]
    assert total["requests"] == 2 and total["prompt_tokens"] == 20 and total["completion_tokens"] == 40
    assert value(scrape(gw.owner), "forgeyard_gateway_requests_total", **counted) == before + 2


@pytest.mark.parametrize("style, cached", [("vllm", 0), ("llama", 4)])
def test_fy_msg_002_a_stream_passes_through_and_its_usage_counts(gw, style, cached):  # noqa: F811
    """FY-MSG-002: a streamed message passes through event by event (event names and data unchanged, nothing added or
    removed); its tokens are message_start's input tokens and message_delta's output tokens, for vLLM (which repeats
    the input tokens in message_delta) and llama.cpp (which reports them only in message_start, with cache reads apart:
    they count as prompt and as cached). The request log row says streamed."""
    for e in (gw.e1, gw.e2):
        e.anthropic = style
    r = msg(keyed(gw.owner, gw.key), stream=True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), r.text
    evs = sse(r.text)
    assert [n for n, _ in evs] == ["message_start", "content_block_start", "content_block_delta", "content_block_delta",
                                   "content_block_delta", "content_block_stop", "message_delta", "message_stop"]
    assert all(n == d["type"] for n, d in evs)
    assert "".join(d["delta"]["text"] for n, d in evs if n == "content_block_delta") == "t0 t1 t2 "
    assert engine_of(gw, r).posts()[-1]["body"] == {"model": "chat", "max_tokens": 64, "messages": ASK, "stream": True}
    row = row_of(gw.owner, r)
    assert (row["endpoint"], row["stream"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"]) == \
        ("messages", True, 10, 20, cached)


def test_fy_msg_003_count_tokens_is_a_request_with_no_tokens(gw, owner):  # noqa: F811
    """FY-MSG-003 (#378): POST /v1/messages/count_tokens reaches the replica's own count_tokens and its answer comes back
    unchanged; it is logged and counted as a request (endpoint messages/count_tokens) with 0 tokens, and counts against
    the key's requests per minute."""
    c = keyed(owner, new_key(owner, "counter", rpm=2)["key"])
    r = msg(c, path="/v1/messages/count_tokens", system="Be brief.")
    assert r.status_code == 200 and r.json() == {"input_tokens": 10}, r.text
    assert engine_of(gw, r).posts("/v1/messages/count_tokens")[-1]["body"] == {
        "model": "chat", "messages": ASK, "system": "Be brief."}
    row = row_of(owner, r)
    assert (row["endpoint"], row["status"], row["prompt_tokens"], row["completion_tokens"]) == \
        ("messages/count_tokens", 200, 0, 0)
    recorder.flush()
    total = owner.get("/api/usage?group=model").json()["total"]
    assert total["requests"] == 1 and total["prompt_tokens"] == 0 and total["completion_tokens"] == 0
    assert msg(c).status_code == 200
    r = msg(c, path="/v1/messages/count_tokens")
    assert r.status_code == 429 and anthropic_error(r)["code"] == "rate_limit_exceeded"
    assert anthropic_error(r)["type"] == "rate_limit_error" and int(r.headers["retry-after"]) > 0


# ------------------------------------------------------------------ the key and the errors
def test_fy_msg_004_x_api_key_opens_only_the_messages_paths(gw):  # noqa: F811
    """FY-MSG-004 (#378): x-api-key is taken on /v1/messages and /v1/messages/count_tokens only: every other /v1 path
    still answers 401 missing_api_key to it. Without a key the Messages answer names both headers; a wrong key and a
    revoked key are 401 authentication_error in Anthropic's shape."""
    c = keyed(gw.owner, gw.key)
    assert msg(c).status_code == 200 and msg(c, path="/v1/messages/count_tokens").status_code == 200
    r = c.post("/v1/chat/completions", json={"model": "chat", "messages": ASK})
    assert r.status_code == 401 and r.json()["error"]["code"] == "missing_api_key"
    assert c.get("/v1/models").status_code == 401
    assert c.post("/v1/embeddings", json={"model": "embed", "input": "hi"}).status_code == 401
    r = msg(api_client(gw.owner))
    e = anthropic_error(r)
    assert r.status_code == 401 and e["code"] == "missing_api_key" and e["type"] == "authentication_error"
    assert "x-api-key" in e["message"] and "Authorization: Bearer" in e["message"]
    r = msg(keyed(gw.owner, "fyk_" + "x" * 43))
    assert r.status_code == 401 and anthropic_error(r)["code"] == "invalid_api_key"
    k = new_key(gw.owner, "temp")
    assert gw.owner.delete(f"/api/keys/{k['api_key']['id']}").status_code == 200
    r = msg(keyed(gw.owner, k["key"]), path="/v1/messages/count_tokens")
    assert r.status_code == 401 and anthropic_error(r)["code"] == "revoked_api_key"


def test_fy_msg_005_errors_have_anthropics_shape(gw, owner):  # noqa: F811
    """FY-MSG-005 (#378): every error on these paths, the gateway's and an engine's in OpenAI's shape (llama.cpp's),
    answers {"type": "error", "error": {"type", "message", "code", …}} with Anthropic's type for its status and
    Forgeyard's code and param kept; an answer already in Anthropic's shape passes as it is; Anthropic's other Messages
    paths (Message Batches) are 404. The request log keeps the code."""
    c = keyed(owner, gw.key)
    r = msg(c, model="nope")
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["code"], e["param"]) == (404, "not_found_error", "model_not_found", "model")
    r = msg(c, model="embed")
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["code"]) == (400, "invalid_request_error", "wrong_endpoint")
    assert "/v1/embeddings" in e["message"]
    r = c.post("/v1/messages", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and anthropic_error(r)["code"] == "invalid_json"
    narrow = keyed(owner, new_key(owner, "narrow", models=["embed"])["key"])
    r = msg(narrow)   # 1.7.1 (#467): as a model that does not exist
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["code"]) == (404, "not_found_error", "model_not_found")
    for engine in (gw.e1, gw.e2):
        engine.status = 400
    r = msg(c)
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["message"]) == (400, "invalid_request_error", "engine says no")
    assert row_of(owner, r)["status"] == 400
    for engine in (gw.e1, gw.e2):
        engine.status = None
    set_state("chat", 0, "starting", "loading")
    set_state("chat", 1, "starting", "loading")
    r = msg(c)
    e = anthropic_error(r)
    assert (r.status_code, e["type"], e["code"]) == (503, "api_error", "no_ready_replica")
    assert row_of(owner, r)["error_code"] == "no_ready_replica"
    r = c.post("/v1/messages/batches", json={"requests": []})
    assert r.status_code == 404 and anthropic_error(r)["code"] == "unknown_endpoint"
    assert "/v1/messages/count_tokens" in anthropic_error(r)["message"]
    assert c.get("/v1/messages/batches/abc").status_code == 404


def test_fy_msg_006_an_answer_in_anthropics_shape_is_kept():
    """FY-MSG-006: `shaped` leaves a success, a stream, an empty error and an error already in Anthropic's shape (vLLM's)
    exactly as they are, and keeps the headers of the one it rewrites (Retry-After, X-Forgeyard-*)."""
    from starlette.responses import JSONResponse, Response

    from forgeyard.gateway import messages

    ok = JSONResponse({"error": "not an error"}, status_code=200)
    assert messages.shaped(ok) is ok
    gone = Response(status_code=499)
    assert messages.shaped(gone) is gone
    vllm = JSONResponse({"type": "error", "error": {"type": "BadRequestError", "message": "too long"}}, status_code=400)
    assert messages.shaped(vllm) is vllm
    busy = JSONResponse({"error": {"message": "busy", "type": "rate_limit_error", "param": None, "code": "queue_full"}},
                        status_code=429, headers={"Retry-After": "3", "X-Forgeyard-Target": "local:x#0"})
    out = messages.shaped(busy)
    assert json.loads(out.body) == {"type": "error", "error": {"type": "rate_limit_error", "message": "busy",
                                                               "code": "queue_full"}}
    assert out.headers["retry-after"] == "3" and out.headers["x-forgeyard-target"] == "local:x#0"
    assert int(out.headers["content-length"]) == len(out.body)
    assert json.loads(messages.shaped(JSONResponse({"error": {"message": "x"}}, status_code=529)).body)["error"][
        "type"] == "overloaded_error"


# ------------------------------------------------------------------ providers
def test_fy_msg_007_providers_are_never_reached(mixed):  # noqa: F811
    """FY-MSG-007 (#378): a route whose tier 1 is a provider (OpenAI's kind, not Anthropic's) uses its local deployment only: when that has no ready
    replica the answer is 503 with the reason (a chat request spills to the provider); a model only providers serve is
    400 endpoint_local_only. The provider sees no Messages request."""
    c = keyed(mixed.owner, mixed.key)
    assert msg(c).status_code == 200
    set_state("chat", 0, "starting", "loading")
    r = msg(c)
    assert r.status_code == 503 and anthropic_error(r)["code"] == "no_ready_replica", r.text
    assert mixed.cloud.posts() == []
    r = mixed.api.post("/v1/chat/completions", json={"model": "chat", "messages": ASK})
    assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:cloudy/gpt-mini"
    r = mixed.owner.post("/api/routes", json={"served_name": "gpt", "api": "openai-chat",
                                              "targets": [{"kind": "provider", "provider_model_id": mixed.pm}]})
    assert r.status_code == 201, r.text
    on = keyed(mixed.owner, cloud_key(mixed.owner, "on-key", "on"))
    r = msg(on, model="gpt")
    e = anthropic_error(r)
    assert r.status_code == 400 and e["code"] == "endpoint_local_only" and "'gpt'" in e["message"]
    r = msg(on, model="gpt", path="/v1/messages/count_tokens")
    assert r.status_code == 400 and anthropic_error(r)["code"] == "endpoint_local_only"
    assert [p for p in mixed.cloud.posts() if "messages" in p["path"]] == []


def test_fy_msg_008_an_own_provider_is_skipped_too(mixed):  # noqa: F811
    """FY-MSG-008: a provider inside your network (not cloud, not Anthropic's kind) is skipped as well: a route it alone serves answers
    endpoint_local_only, and nothing reaches it."""
    own = FakeCloud("own")
    try:
        p = add_provider(mixed.owner, own, name="inhouse", external=False)
        r = mixed.owner.post("/api/routes", json={"served_name": "house", "api": "openai-chat", "targets": [
            {"kind": "provider", "provider_model_id": model_id(p, "gpt-mini")}]})
        assert r.status_code == 201, r.text
        r = msg(keyed(mixed.owner, new_key(mixed.owner, "plain")["key"]), model="house")
        assert r.status_code == 400 and anthropic_error(r)["code"] == "endpoint_local_only", r.text
        assert own.posts() == []
    finally:
        own.close()


# ------------------------------------------------------------------ tools, images, the estimate
def test_fy_msg_009_tools_go_only_to_deployments_that_call_them(tl):  # noqa: F811
    """FY-MSG-009 (#378): a message with `tools` reaches Qwen3 on vLLM and its tool_use block comes back; to Gemma 3
    with no parser it is 400 tools_not_supported (Anthropic's shape) and never reaches the engine, also for
    count_tokens; with tool_choice {"type": "none"} it is served; on a route of Gemma 3 then Qwen3 it goes to Qwen3."""
    c = keyed(tl.owner, new_key(tl.owner, "agent")["key"])
    r = msg(c, model="q", tools=WEATHER)
    assert r.status_code == 200, r.text
    assert r.json()["content"] == [{"type": "tool_use", "id": "call-1", "name": "get_weather", "input": {"city": "Taipei"}}]
    assert r.json()["stop_reason"] == "tool_use" and tl.engines["q"].posts("/v1/messages")[-1]["body"]["tools"] == WEATHER
    for path in ("/v1/messages", "/v1/messages/count_tokens"):
        r = msg(c, model="g3", path=path, tools=WEATHER)
        e = anthropic_error(r)
        assert r.status_code == 400 and e["code"] == "tools_not_supported" and e["param"] == "tools", r.text
    assert tl.engines["g3"].posts() == []
    assert msg(c, model="g3", tools=WEATHER, tool_choice={"type": "none"}).status_code == 200
    assert msg(c, model="g3").status_code == 200
    set_tiers(tl.owner, "g3", [[("local", deployment_id(tl.owner, "g3"))], [("local", deployment_id(tl.owner, "q"))]])
    r = msg(c, model="g3", tools=WEATHER, stream=True)
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:q#")
    assert [d["content_block"]["type"] for n, d in sse(r.text) if n == "content_block_start"] == ["tool_use"]


def image(source: dict) -> dict:
    return {"type": "image", "source": source}


def with_images(*blocks) -> list:
    return [{"role": "user", "content": [{"type": "text", "text": "What is in it?"}, *blocks]}]


def test_fy_msg_010_images_go_only_to_deployments_that_take_them(mm):  # noqa: F811
    """FY-MSG-010 (#378): an image block (base64, or inside a tool_result) counts like a chat image part: to a text-only
    deployment 400 media_not_supported, more than a deployment takes 400 too_many_media_items, to a vision deployment
    the block arrives as it came; usage counts the images."""
    c = keyed(mm.owner, mm.key)
    b64 = image({"type": "base64", "media_type": "image/png", "data": PNG_B64})
    r = msg(c, model="txt", messages=with_images(b64))
    assert r.status_code == 400 and anthropic_error(r)["code"] == "media_not_supported", r.text
    assert mm.engines["txt"].posts() == []
    in_result = {"type": "tool_result", "tool_use_id": "call-1", "content": [b64]}
    r = msg(c, model="vlg", messages=with_images(b64, in_result))
    assert r.status_code == 400 and anthropic_error(r)["code"] == "too_many_media_items", r.text
    r = msg(c, model="vl", messages=with_images(b64, in_result))
    assert r.status_code == 200, r.text
    assert mm.engines["vl"].posts("/v1/messages")[-1]["body"]["messages"] == with_images(b64, in_result)
    r = msg(c, model="vl", path="/v1/messages/count_tokens", messages=with_images(b64))
    assert r.status_code == 200
    r = msg(c, model="txt", path="/v1/messages/count_tokens", messages=with_images(b64))
    assert r.status_code == 400 and anthropic_error(r)["code"] == "media_not_supported"


def test_fy_msg_011_image_urls_are_fetched_by_the_gateway(mm):  # noqa: F811
    """FY-MSG-011 (#378): an image block with a URL source is fetched by the gateway through the media rules and
    reaches the engine as a data: URI (an engine never fetches a URL); a refused scheme, a redirect to the metadata
    address, a source that is neither base64 nor url and a base64 source that is not an image are 400; nothing reaches
    the engine then."""
    c = keyed(mm.owner, mm.key)
    r = msg(c, model="vl", messages=with_images(image({"type": "url", "url": f"{mm.media.url}/img.png"})))
    assert r.status_code == 200, r.text
    got = mm.engines["vl"].posts("/v1/messages")[-1]["body"]["messages"][0]["content"][1]
    assert got == image({"type": "url", "url": "data:image/png;base64," + PNG_B64})
    assert mm.media.hits == ["/img.png"]
    before = len(mm.engines["vl"].posts())
    for source, code in (({"type": "url", "url": "file:///etc/passwd"}, "media_url_refused"),
                         ({"type": "url", "url": f"{mm.media.url}/to-metadata"}, "media_url_refused"),
                         ({"type": "file", "file_id": "file_1"}, "invalid_content_part"),
                         ({"type": "base64", "media_type": "text/plain", "data": "aGk="}, "invalid_media_data")):
        r = msg(c, model="vl", messages=with_images(image(source)))
        assert r.status_code == 400 and anthropic_error(r)["code"] == code, (source, r.text)
    assert len(mm.engines["vl"].posts()) == before


def test_fy_msg_012_the_system_prompt_counts_toward_the_estimate(tl):  # noqa: F811
    """FY-MSG-012 (#378): on a route that spills a long prompt, a message whose `system` prompt makes it longer than the
    first deployment's context (4,096) goes to the next tier (spilled: too_long); the same message without it stays.
    A chat request is estimated as before: a `system` field there is not counted."""
    set_tiers(tl.owner, "q", [[("local", deployment_id(tl.owner, "q"))], [("local", deployment_id(tl.owner, "g3own"))]],
              spill_on_long_prompt=True)
    c = keyed(tl.owner, new_key(tl.owner, "agent")["key"])
    long = "x" * 15000                     # ~5,000 tokens estimated
    r = msg(c, model="q", system=long)
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:g3own#"), r.headers
    assert r.headers["x-forgeyard-spilled"] == "too_long"
    r = msg(c, model="q", system=[{"type": "text", "text": long}])
    assert r.headers["x-forgeyard-target"].startswith("local:g3own#")
    r = msg(c, model="q", system="Be brief.")
    assert r.headers["x-forgeyard-target"].startswith("local:q#") and "x-forgeyard-spilled" not in r.headers
    r = tl.api.post("/v1/chat/completions", json={"model": "q", "messages": ASK, "system": long, "max_tokens": 64})
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:q#")


# ------------------------------------------------------------------ streams that break, sleep, batches, Playground
def test_fy_msg_013_a_broken_stream_ends_with_an_anthropic_error_event(gw):  # noqa: F811
    """FY-MSG-013 (#378): a Messages stream that breaks off after its first delta ends with an `error` event in
    Anthropic's shape (code upstream_stream_broken); the events before it pass unchanged."""
    for e in (gw.e1, gw.e2):
        e.cut_after = 1
    r = msg(keyed(gw.owner, gw.key), stream=True)
    evs = sse(r.text)
    assert r.status_code == 200 and [n for n, _ in evs[:3]] == ["message_start", "content_block_start",
                                                                 "content_block_delta"]
    name, data = evs[-1]
    assert name == "error" and data["type"] == "error" and data["error"]["type"] == "api_error"
    assert data["error"]["code"] == "upstream_stream_broken" and "broke off" in data["error"]["message"]


def test_fy_msg_014_a_message_wakes_a_sleeping_model(gw):  # noqa: F811
    """FY-MSG-014 (#378): a message to a model that is asleep wakes it and is answered once a replica is ready."""
    from tests.test_wake import background, gw_targets, in_line, nap, wake_up, workload

    nap(gw.owner)
    t, out = background(lambda: msg(keyed(gw.owner, gw.key)))
    in_line()
    assert workload("chat").desired_state == "running"
    wake_up("chat", gw_targets(gw))
    t.join(15)
    assert out["r"].status_code == 200 and out["r"].json()["type"] == "message", out["r"].text


def test_fy_msg_015_batches_and_the_playground_do_not_take_messages(gw):  # noqa: F811
    """FY-MSG-015 (#378): a batch input line calling /v1/messages is refused (invalid_url), and so is a batch for the
    endpoint (invalid_endpoint); the Playground has no Messages path (404)."""
    from tests.test_batch_files import jsonl, line, upload

    r = upload(gw.api, jsonl(line("a"), line("b", "/v1/messages", body={"model": "chat", "max_tokens": 8, "messages": ASK})))
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_url", r.text
    good = upload(gw.api, jsonl(line("a")))
    assert good.status_code == 200, good.text
    for endpoint in ("/v1/messages", "/v1/messages/count_tokens"):
        r = gw.api.post("/v1/batches", json={"input_file_id": good.json()["id"], "endpoint": endpoint,
                                             "completion_window": "24h"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_endpoint", r.text
    for path in ("messages", "messages/count_tokens"):
        r = gw.owner.post(f"/api/playground/{path}", json={"model": "chat", "max_tokens": 8, "messages": ASK})
        assert r.status_code == 404, r.text
    assert gw.e1.posts("/v1/messages") == gw.e2.posts("/v1/messages") == []


def test_fy_msg_016_ready_replicas_only_and_balanced(gw):  # noqa: F811
    """FY-MSG-016: messages are balanced over the ready replicas like chat requests: with both ready, four requests
    reach both engines; with one starting, only the other."""
    c = keyed(gw.owner, gw.key)
    for _ in range(4):
        assert msg(c).status_code == 200
    assert gw.e1.posts("/v1/messages") and gw.e2.posts("/v1/messages")
    set_state("chat", 1, "starting", "loading")
    n = len(gw.e2.posts())
    for _ in range(3):
        assert msg(c).headers["x-forgeyard-replica"] == "chat#0"
    assert len(gw.e2.posts()) == n


# ------------------------------------------------------------------ usage as the engines report it (captured)
CAPTURED = Path(__file__).parent / "fixtures" / "messages_usage"


@pytest.mark.parametrize("engine, completion", [("llamacpp", 200), ("vllm", 42)])
def test_fy_msg_026_a_captured_streams_whole_prompt_is_counted(gw, engine, completion):  # noqa: F811
    """FY-MSG-026 (#378): streams captured from llama.cpp 1.0.0 (Qwen3-1.7B GGUF) and vLLM 0.32 (Qwen3-0.6B) for a
    prompt of 17 and 21 tokens, 16 of them read from the engine's prompt cache. Anthropic's `input_tokens` leaves cache
    reads out: llama.cpp says 1 in message_start and nothing in message_delta; vLLM says its total 21 in message_start,
    then 5 and the 16 cache reads in message_delta. The stream passes byte for byte, and the request log counts the
    whole prompt (input + cache reads: 17, 21) with 16 cached, never only the uncached part."""
    raw = (CAPTURED / f"{engine}-stream.sse").read_bytes()
    for e in (gw.e1, gw.e2):
        e.messages_replay = (raw, b"{}")
    r = msg(keyed(gw.owner, gw.key), stream=True)
    assert r.status_code == 200 and r.content == raw, r.text
    row = row_of(gw.owner, r)
    prompt = {"llamacpp": 17, "vllm": 21}[engine]
    assert (row["stream"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"]) == \
        (True, prompt, completion, 16)


def test_fy_msg_027_a_captured_plain_answers_whole_prompt_is_counted(gw):  # noqa: F811
    """FY-MSG-027 (#378): the usage of plain answers captured from the same engines, cold and then with 16 prompt
    tokens cached: the request log counts input + cache reads + cache writes as the prompt (17 for llama.cpp, 21 for
    vLLM, whose cold answer reports its 16 cached tokens as written), and the cache reads as cached."""
    plain = json.loads((CAPTURED / "plain-usage.json").read_text())
    expected = {"llamacpp": [(17, 200, 0), (17, 200, 16)], "vllm": [(21, 40, 0), (21, 41, 16)]}
    c = keyed(gw.owner, gw.key)
    for engine, usages in expected.items():
        for usage, want in zip(plain[engine], usages):
            answer = {"id": "msg-1", "type": "message", "role": "assistant", "model": "chat", "stop_reason": "end_turn",
                      "stop_sequence": None, "content": [{"type": "text", "text": "1, 2, 3"}], "usage": usage}
            for e in (gw.e1, gw.e2):
                e.messages_replay = (b"", json.dumps(answer).encode())
            r = msg(c)
            assert r.status_code == 200 and r.json()["usage"] == usage, r.text
            row = row_of(gw.owner, r)
            assert (row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"]) == want, (engine, usage)
