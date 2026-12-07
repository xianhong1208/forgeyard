"""OpenAI's Responses API at the gateway (1.6.7, #378; forgeyard/gateway/responses.py; FY-RSP-*): POST /v1/responses
passed through to local replicas, stateless (previous_response_id, conversation, background and item references
refused; `store` sent as false; the stored-response paths 404), built-in tools refused and function tools only to
deployments that call tools, images and files under the media rules, `instructions` and `max_output_tokens` in the
estimate and the key's limits, usage from a plain answer and from response.completed (cached and reasoning tokens
included), a broken stream ending in OpenAI's Responses error events, providers of other kinds never reached, not in batches or the
Playground.

The engines are tests/gateway_helpers.py's FakeEngine answering in vLLM 0.32's and llama.cpp 1.0.0's Responses shapes
(read from their source at v0.32.0 and b12359: vllm/entrypoints/openai/responses/{protocol,serving,streaming_events}.py,
tools/server/server-task.cpp)."""

from __future__ import annotations

import base64

import pytest

from forgeyard.gateway.usage import recorder
from tests.cloud_helpers import FakeCloud, add_provider, cloud_key, deployment_id, model_id, set_tiers
from tests.gateway_helpers import new_key, set_state
from tests.test_gateway import err, gw  # noqa: F401  (the fixture)
from tests.test_messages import engine_of, row_of, sse
from tests.test_metrics import scrape, value
from tests.test_multimodal import PNG, mm  # noqa: F401  (the fixture)
from tests.test_routing import mixed  # noqa: F401  (the fixture)
from tests.test_tool_parsers import tl  # noqa: F401  (the fixture)

WEATHER = [{"type": "function", "name": "get_weather", "description": "The weather in a city",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}]
PNG_URI = "data:image/png;base64," + base64.b64encode(PNG).decode()
TEXT = "t0 t1 t2 "     # the fake engine's answer: its three stream deltas joined


def rsp(c, model: str = "chat", **extra):
    return c.post("/v1/responses", json={"model": model, "input": "hi", **extra})


def requests_counted(c, status: str = "200") -> float:
    return value(scrape(c), "forgeyard_gateway_requests_total", endpoint="responses", model="chat", status=status,
                 source="api", target="local")


# ------------------------------------------------------------------ passing through
@pytest.mark.parametrize("style, reasoning", [("vllm", 5), ("llama", 0)])
def test_fy_rsp_001_a_response_reaches_a_replica_and_its_usage_counts(gw, style, reasoning):  # noqa: F811
    """FY-RSP-001: POST /v1/responses reaches /v1/responses of a replica with the replica's internal key (never the
    client's), the body as it came with only `model` replaced and `store: false` added, and the answer comes back
    unchanged. The request log row says endpoint `responses`, not streamed, the input and output tokens, the 4 cached
    input tokens and (vLLM) the 5 reasoning tokens from the details; usage and /metrics count it."""
    for e in (gw.e1, gw.e2):
        e.responses = style
    before = requests_counted(gw.owner)
    r = rsp(gw.api, instructions="Be brief.", temperature=0.2)
    assert r.status_code == 200, r.text
    engine = engine_of(gw, r)
    assert r.json() == engine.response_object({"model": "chat", "instructions": "Be brief."}, "completed")
    [seen] = engine.posts("/v1/responses")
    assert seen["auth"] == f"Bearer {engine.secret}" and gw.key not in str(seen["headers"])
    assert seen["body"] == {"model": "chat", "input": "hi", "instructions": "Be brief.", "temperature": 0.2,
                            "store": False}
    row = row_of(gw.owner, r)
    assert (row["endpoint"], row["status"], row["stream"], row["prompt_tokens"], row["completion_tokens"],
            row["cached_tokens"], row["reasoning_tokens"]) == ("responses", 200, False, 10, 20, 4, reasoning)
    recorder.flush()
    total = gw.owner.get("/api/usage?group=model").json()["total"]
    assert total["requests"] == 1 and total["prompt_tokens"] == 10 and total["completion_tokens"] == 20
    assert requests_counted(gw.owner) == before + 1


@pytest.mark.parametrize("style, reasoning", [("vllm", 5), ("llama", 0)])
def test_fy_rsp_002_a_stream_passes_through_and_its_usage_counts(gw, style, reasoning):  # noqa: F811
    """FY-RSP-002: a streamed response passes through event by event (event names and data unchanged, nothing added or
    removed, no usage chunk asked for); its tokens are response.completed's usage, with cached and reasoning tokens.
    The request log row says streamed."""
    for e in (gw.e1, gw.e2):
        e.responses = style
    r = rsp(gw.api, stream=True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream"), r.text
    evs = sse(r.text)
    assert [n for n, _ in evs] == ["response.created", "response.in_progress", "response.output_item.added",
                                   "response.content_part.added", "response.output_text.delta",
                                   "response.output_text.delta", "response.output_text.delta",
                                   "response.output_text.done", "response.content_part.done",
                                   "response.output_item.done", "response.completed"]
    assert all(n == d["type"] for n, d in evs)
    assert "".join(d["delta"] for n, d in evs if n == "response.output_text.delta") == TEXT
    assert engine_of(gw, r).posts()[-1]["body"] == {"model": "chat", "input": "hi", "stream": True, "store": False}
    row = row_of(gw.owner, r)
    assert (row["endpoint"], row["stream"], row["prompt_tokens"], row["completion_tokens"], row["cached_tokens"],
            row["reasoning_tokens"]) == ("responses", True, 10, 20, 4, reasoning)


def test_fy_rsp_003_ready_replicas_only_and_balanced(gw):  # noqa: F811
    """FY-RSP-003: responses are balanced over the ready replicas like chat requests: with both ready, four requests
    reach both engines; with one starting, only the other."""
    for _ in range(4):
        assert rsp(gw.api).status_code == 200
    assert gw.e1.posts("/v1/responses") and gw.e2.posts("/v1/responses")
    set_state("chat", 1, "starting", "loading")
    n = len(gw.e2.posts())
    for _ in range(3):
        assert rsp(gw.api).headers["x-forgeyard-replica"] == "chat#0"
    assert len(gw.e2.posts()) == n


# ------------------------------------------------------------------ stateless
def test_fy_rsp_004_what_needs_stored_state_is_refused(gw):  # noqa: F811
    """FY-RSP-004 (#378, D3): previous_response_id, conversation, background: true and an item_reference input item are
    400 response_state_not_supported in OpenAI's shape, naming the field and saying to send the whole input; nothing
    reaches the engine and the request log keeps the code. `background: false`, `store: true` and a replayed
    conversation (earlier output and function call items in `input`) are served, the engine getting `store: false`."""
    item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}
    for extra, param in (({"previous_response_id": "resp_1"}, "previous_response_id"),
                         ({"conversation": "conv_1"}, "conversation"),
                         ({"background": True}, "background"),
                         ({"input": [item, {"type": "item_reference", "id": "msg_1"}]}, "input")):
        r = rsp(gw.api, **extra)
        e = err(r)
        assert (r.status_code, e["code"], e["param"], e["type"]) == \
            (400, "response_state_not_supported", param, "invalid_request_error"), (extra, r.text)
        assert "store" in e["message"]
        assert row_of(gw.owner, r)["error_code"] == "response_state_not_supported"
    assert "whole conversation" in err(rsp(gw.api, previous_response_id="resp_1"))["message"]
    assert gw.e1.posts() == gw.e2.posts() == []
    replay = [item, {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hello"}]},
              {"type": "function_call", "call_id": "call_1", "name": "get_weather", "arguments": "{}"},
              {"type": "function_call_output", "call_id": "call_1", "output": "sunny"}]
    r = rsp(gw.api, input=replay, background=False, store=True)
    assert r.status_code == 200, r.text
    body = engine_of(gw, r).posts()[-1]["body"]
    assert body["store"] is False and body["input"] == replay and body["background"] is False


def test_fy_rsp_005_stored_response_paths_are_404(gw):  # noqa: F811
    """FY-RSP-005 (#378): retrieving, deleting or cancelling a response and listing its input items answer 404
    response_not_stored (Forgeyard keeps none); any other path under /v1/responses is 404 unknown_endpoint. Nothing
    reaches an engine."""
    for method, path in (("GET", "resp_1"), ("DELETE", "resp_1"), ("POST", "resp_1/cancel"),
                         ("GET", "resp_1/input_items")):
        r = gw.api.request(method, f"/v1/responses/{path}")
        assert r.status_code == 404 and err(r)["code"] == "response_not_stored", (method, path, r.text)
        assert "does not store" in err(r)["message"]
    for method, path in (("POST", "input_tokens"), ("POST", "compact"), ("PUT", "resp_1"), ("GET", "resp_1/x/y")):
        r = gw.api.request(method, f"/v1/responses/{path}", json={"model": "chat", "input": "hi"})
        assert r.status_code == 404 and err(r)["code"] == "unknown_endpoint", (method, path, r.text)
    assert gw.e1.posts() == gw.e2.posts() == []


# ------------------------------------------------------------------ tools
def test_fy_rsp_006_built_in_tools_are_refused(gw):  # noqa: F811
    """FY-RSP-006 (#378): a built-in tool (web_search, file_search, code_interpreter, computer_use_preview,
    image_generation, mcp), alone or next to a function tool, is 400 tool_type_not_supported naming its type; nothing
    reaches the engine. Function tools alone are served."""
    for tool in ({"type": "web_search"}, {"type": "file_search", "vector_store_ids": ["vs_1"]},
                 {"type": "code_interpreter", "container": {"type": "auto"}},
                 {"type": "computer_use_preview", "display_width": 1024, "display_height": 768, "environment": "linux"},
                 {"type": "image_generation"}, {"type": "mcp", "server_label": "x", "server_url": "https://x.test"}):
        r = rsp(gw.api, tools=[*WEATHER, tool])
        e = err(r)
        assert (r.status_code, e["code"], e["param"]) == (400, "tool_type_not_supported", "tools"), (tool, r.text)
        assert tool["type"] in e["message"] and "`function` tools only" in e["message"]
    assert gw.e1.posts() == gw.e2.posts() == []


def test_fy_rsp_007_function_tools_go_only_to_deployments_that_call_them(tl):  # noqa: F811
    """FY-RSP-007 (#378): a response with function tools reaches Qwen3 on vLLM and its function_call item comes back,
    plain and streamed; to Gemma 3 with no parser it is 400 tools_not_supported and never reaches the engine; with
    tool_choice "none" it is served; on a route of Gemma 3 then Qwen3 it goes to Qwen3."""
    r = rsp(tl.api, model="q", tools=WEATHER)
    assert r.status_code == 200, r.text
    [call] = r.json()["output"]
    assert (call["type"], call["name"], call["arguments"]) == ("function_call", "get_weather", '{"city": "Taipei"}')
    assert tl.engines["q"].posts("/v1/responses")[-1]["body"]["tools"] == WEATHER
    r = rsp(tl.api, model="q", tools=WEATHER, stream=True)
    assert [d["item"]["type"] for n, d in sse(r.text) if n == "response.output_item.done"] == ["function_call"]
    r = rsp(tl.api, model="g3", tools=WEATHER)
    e = err(r)
    assert (r.status_code, e["code"], e["param"]) == (400, "tools_not_supported", "tools"), r.text
    assert tl.engines["g3"].posts() == []
    assert rsp(tl.api, model="g3", tools=WEATHER, tool_choice="none").status_code == 200
    set_tiers(tl.owner, "g3", [[("local", deployment_id(tl.owner, "g3"))], [("local", deployment_id(tl.owner, "q"))]])
    r = rsp(tl.api, model="g3", tools=WEATHER)
    assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:q#")


# ------------------------------------------------------------------ images and files
def with_parts(*parts, role="user") -> list:
    return [{"type": "message", "role": role, "content": [{"type": "input_text", "text": "What is in it?"}, *parts]}]


def test_fy_rsp_008_images_go_only_to_deployments_that_take_them(mm):  # noqa: F811
    """FY-RSP-008 (#378): an input_image part (in a message, or in a function call's output) counts like a chat image
    part: to a text-only deployment 400 media_not_supported, more than a deployment takes 400 too_many_media_items, to
    a vision deployment the request arrives as it came; usage counts the images. An input_file is refused where no
    deployment takes files."""
    img = {"type": "input_image", "image_url": PNG_URI, "detail": "auto"}
    r = rsp(mm.api, model="txt", input=with_parts(img))
    assert r.status_code == 400 and err(r)["code"] == "media_not_supported", r.text
    assert mm.engines["txt"].posts() == []
    output = {"type": "function_call_output", "call_id": "call_1", "output": [img]}
    r = rsp(mm.api, model="vlg", input=[*with_parts(img), output])
    assert r.status_code == 400 and err(r)["code"] == "too_many_media_items", r.text
    r = rsp(mm.api, model="vl", input=[*with_parts(img), output])
    assert r.status_code == 200, r.text
    assert mm.engines["vl"].posts("/v1/responses")[-1]["body"]["input"] == [*with_parts(img), output]
    pdf = {"type": "input_file", "filename": "a.pdf", "file_data": "data:application/pdf;base64,JVBERi0="}
    r = rsp(mm.api, model="txt", input=with_parts(pdf))
    assert r.status_code == 400 and err(r)["code"] == "file_input_not_supported", r.text
    recorder.flush()
    rows = mm.owner.get("/api/usage?group=model").json()["rows"]
    assert any(x.get("media_items") == 2 for x in rows), rows


def test_fy_rsp_009_image_urls_are_fetched_by_the_gateway(mm):  # noqa: F811
    """FY-RSP-009 (#378): an input_image with an http(s) URL is fetched by the gateway through the media rules and
    reaches the engine as a data: URI (an engine never fetches a URL); a refused scheme, a redirect to the metadata
    address, a file id, a file URL, a file that is not a data: URI and an unknown part type are 400 (param `input` for
    the part's own checks); nothing reaches the engine then."""
    r = rsp(mm.api, model="vl", input=with_parts({"type": "input_image", "image_url": f"{mm.media.url}/img.png"}))
    assert r.status_code == 200, r.text
    got = mm.engines["vl"].posts("/v1/responses")[-1]["body"]["input"][0]["content"][1]
    assert got == {"type": "input_image", "image_url": PNG_URI}
    assert mm.media.hits == ["/img.png"]
    before = len(mm.engines["vl"].posts())
    for part, code in (({"type": "input_image", "image_url": "file:///etc/passwd"}, "media_url_refused"),
                       ({"type": "input_image", "image_url": f"{mm.media.url}/to-metadata"}, "media_url_refused"),
                       ({"type": "input_image", "file_id": "file_1"}, "invalid_content_part"),
                       ({"type": "input_file", "file_id": "file_1"}, "invalid_media_data"),
                       ({"type": "input_file", "file_url": "https://example.com/a.pdf"}, "invalid_media_data"),
                       ({"type": "input_file", "file_data": "JVBERi0="}, "invalid_media_data"),
                       ({"type": "input_audio", "input_audio": {"data": "AAAA", "format": "wav"}},
                        "invalid_content_part")):
        r = rsp(mm.api, model="vl", input=with_parts(part))
        assert r.status_code == 400 and err(r)["code"] == code, (part, r.text)
        if code != "media_url_refused" or "file:" in part["image_url"]:
            assert err(r)["param"] == "input", (part, r.text)
    assert len(mm.engines["vl"].posts()) == before


# ------------------------------------------------------------------ the estimate and the key's limits
def test_fy_rsp_010_instructions_and_max_output_tokens_count(tl, owner):  # noqa: F811
    """FY-RSP-010 (#378): on a route that spills a long prompt, `instructions` that make the request longer than the
    first deployment's context (4,096) send it to the next tier (spilled: too_long), and so does a `max_output_tokens`
    that does not fit; the same request without them stays. A key's tokens per minute hold `max_output_tokens`: with
    a limit of 1,000, a request asking 900 is admitted and a second one is 429."""
    set_tiers(tl.owner, "q", [[("local", deployment_id(tl.owner, "q"))], [("local", deployment_id(tl.owner, "g3own"))]],
              spill_on_long_prompt=True)
    long = "x" * 15000                     # ~5,000 tokens estimated
    for extra in ({"instructions": long}, {"max_output_tokens": 5000}):
        r = rsp(tl.api, model="q", **extra)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:g3own#"), (extra, r.headers)
        assert r.headers["x-forgeyard-spilled"] == "too_long"
    r = rsp(tl.api, model="q", instructions="Be brief.", max_output_tokens=64)
    assert r.headers["x-forgeyard-target"].startswith("local:q#") and "x-forgeyard-spilled" not in r.headers
    from tests.gateway_helpers import api_client

    c = api_client(owner, new_key(owner, "tight", tpm=1000)["key"])
    tl.engines["q"].usage = {"prompt_tokens": 500, "completion_tokens": 400, "total_tokens": 900}
    assert rsp(c, model="q", max_output_tokens=900).status_code == 200
    r = rsp(c, model="q", max_output_tokens=900)
    assert r.status_code == 429 and err(r)["code"] == "rate_limit_exceeded", r.text


# ------------------------------------------------------------------ providers
def test_fy_rsp_011_providers_of_other_kinds_are_never_reached(mixed):  # noqa: F811
    """FY-RSP-011 (#378): a route whose tier 1 is a provider of a kind that does not take the Responses API (here
    Anthropic) uses its local deployment only: when that has no ready replica the answer is 503 with the reason (a chat
    request spills to the provider); a model only such providers serve, in the cloud or inside your network, is 400
    endpoint_local_only. No such provider sees a Responses request (OpenAI and Azure OpenAI providers do:
    tests/test_responses_providers.py)."""
    anth = FakeCloud("anth", style="anthropic")
    own = FakeCloud("own")
    try:
        p = add_provider(mixed.owner, anth, name="anth", kind="anthropic")
        apm = model_id(p, "gpt-mini")
        set_tiers(mixed.owner, "chat", [[("local", mixed.dep)], [("provider", apm)]])
        assert rsp(mixed.api).status_code == 200
        set_state("chat", 0, "starting", "loading")
        r = rsp(mixed.api)
        assert r.status_code == 503 and err(r)["code"] == "no_ready_replica", r.text
        r = mixed.api.post("/v1/chat/completions", json={"model": "chat", "messages": [{"role": "user",
                                                                                       "content": "hi"}]})
        assert r.status_code == 200 and r.headers["x-forgeyard-target"] == "provider:anth/gpt-mini"
        r = mixed.owner.post("/api/routes", json={"served_name": "claude", "api": "openai-chat",
                                                  "targets": [{"kind": "provider", "provider_model_id": apm}]})
        assert r.status_code == 201, r.text
        from tests.gateway_helpers import api_client

        on = api_client(mixed.owner, cloud_key(mixed.owner, "on-key", "on"))
        r = rsp(on, model="claude")
        e = err(r)
        assert r.status_code == 400 and e["code"] == "endpoint_local_only" and "'claude'" in e["message"], r.text
        p = add_provider(mixed.owner, own, name="inhouse", kind="openai_compatible", external=False, allow_http=True)
        r = mixed.owner.post("/api/routes", json={"served_name": "house", "api": "openai-chat", "targets": [
            {"kind": "provider", "provider_model_id": model_id(p, "gpt-mini")}]})
        assert r.status_code == 201, r.text
        r = rsp(api_client(mixed.owner, new_key(mixed.owner, "plain")["key"]), model="house")
        assert r.status_code == 400 and err(r)["code"] == "endpoint_local_only", r.text
        assert own.posts() == []
        assert [p for p in anth.posts() if "responses" in p["path"]] == []
    finally:
        anth.close()
        own.close()


# ------------------------------------------------------------------ streams that break, sleep, batches, Playground
@pytest.mark.parametrize("style", ["vllm", "llama"])
def test_fy_rsp_012_a_broken_stream_ends_with_responses_error_events(gw, style):  # noqa: F811
    """FY-RSP-012 (#378): a Responses stream that breaks off after its first delta ends with an `error` event (code
    upstream_stream_broken) and a `response.failed` event for the same response id, status failed, in OpenAI's
    Responses shape, numbered after the engine's last event (or after the events passed, for llama.cpp, which numbers
    none); the events before them pass unchanged."""
    for e in (gw.e1, gw.e2):
        e.responses = style
        e.cut_after = 1
    r = rsp(gw.api, stream=True)
    evs = sse(r.text)
    assert r.status_code == 200 and [n for n, _ in evs[:5]] == [
        "response.created", "response.in_progress", "response.output_item.added", "response.content_part.added",
        "response.output_text.delta"]
    (n1, error), (n2, failed) = evs[-2:]
    assert (n1, error["type"], error["code"]) == ("error", "error", "upstream_stream_broken"), error
    assert "broke off" in error["message"]
    assert (n2, failed["type"], failed["response"]["status"]) == ("response.failed", "response.failed", "failed")
    assert failed["response"]["id"] == evs[0][1]["response"]["id"] and failed["response"]["error"]["message"]
    assert [error["sequence_number"], failed["sequence_number"]] == [5, 6]   # 5 events passed, numbered 0 to 4
    assert row_of(gw.owner, r)["status"] == 502


def test_fy_rsp_013_a_response_wakes_a_sleeping_model(gw):  # noqa: F811
    """FY-RSP-013 (#378): a response for a model that is asleep wakes it and is answered once a replica is ready."""
    from tests.test_wake import background, gw_targets, in_line, nap, wake_up, workload

    nap(gw.owner)
    t, out = background(lambda: rsp(gw.api))
    in_line()
    assert workload("chat").desired_state == "running"
    wake_up("chat", gw_targets(gw))
    t.join(15)
    assert out["r"].status_code == 200 and out["r"].json()["object"] == "response", out["r"].text


def test_fy_rsp_014_batches_and_the_playground_do_not_take_responses(gw):  # noqa: F811
    """FY-RSP-014 (#378): a batch input line calling /v1/responses is refused (invalid_url), and so is a batch for the
    endpoint (invalid_endpoint); the Playground has no Responses path (404)."""
    from tests.test_batch_files import jsonl, line, upload

    r = upload(gw.api, jsonl(line("a"), line("b", "/v1/responses", body={"model": "chat", "input": "hi"})))
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_url", r.text
    good = upload(gw.api, jsonl(line("a")))
    assert good.status_code == 200, good.text
    r = gw.api.post("/v1/batches", json={"input_file_id": good.json()["id"], "endpoint": "/v1/responses",
                                         "completion_window": "24h"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_endpoint", r.text
    r = gw.owner.post("/api/playground/responses", json={"model": "chat", "input": "hi"})
    assert r.status_code == 404, r.text
    assert gw.e1.posts("/v1/responses") == gw.e2.posts("/v1/responses") == []


def test_fy_rsp_015_an_engine_error_keeps_openais_shape(gw):  # noqa: F811
    """FY-RSP-015 (#378): an engine's 400 (llama.cpp answers one for an input it cannot convert) passes back as it
    came, in OpenAI's shape, and the request log keeps its status; a model that is not a chat model is 400
    wrong_endpoint, an unknown one 404 model_not_found."""
    for e in (gw.e1, gw.e2):
        e.status = 400
        e.error_message = "'input_file' is not supported by llamacpp at this moment"
    r = rsp(gw.api)
    assert r.status_code == 400 and err(r)["message"] == "'input_file' is not supported by llamacpp at this moment"
    assert row_of(gw.owner, r)["status"] == 400
    r = rsp(gw.api, model="embed")
    assert r.status_code == 400 and err(r)["code"] == "wrong_endpoint" and "/v1/embeddings" in err(r)["message"]
    r = rsp(gw.api, model="nope")
    assert r.status_code == 404 and err(r)["code"] == "model_not_found"


def test_fy_rsp_016_responses_usage_reads_the_details():
    """FY-RSP-016 (#378): Responses usage is read as OpenAI defines it: input_tokens is the whole prompt (cached and
    written tokens are a part of it, not added), reasoning tokens are a part of output_tokens. Anthropic's usage, whose
    input_tokens leaves cache reads out, is read as before."""
    from forgeyard.gateway.quirks import read_usage

    u = read_usage({"input_tokens": 21, "input_tokens_details": {"cached_tokens": 16, "cache_write_tokens": 2},
                    "output_tokens": 40, "output_tokens_details": {"reasoning_tokens": 30}, "total_tokens": 61})
    assert (u.prompt, u.completion, u.cached, u.cache_write, u.reasoning) == (21, 40, 16, 2, 30)
    u = read_usage({"input_tokens": 17, "output_tokens": 200, "total_tokens": 217,
                    "input_tokens_details": {"cached_tokens": 16}})
    assert (u.prompt, u.completion, u.cached, u.reasoning) == (17, 200, 16, 0)
    u = read_usage({"input_tokens": 1, "cache_read_input_tokens": 16, "output_tokens": 200})
    assert (u.prompt, u.cached) == (17, 16)
