"""The text walker of the extension interface (1.7.1, #193; forgeyard/gateway/texts.py): for each of the five body shapes
a provider is sent, every string a person or a program wrote is passed to the function and nothing else is; tool-call
arguments sent as a JSON string stay valid JSON and go out byte for byte when nothing changed; what it cannot read is
named; the body given is never changed; an endpoint it does not know raises (FY-TXT-*)."""

from __future__ import annotations

import copy
import json
import re

import pytest

from forgeyard.gateway import texts

MARK = re.compile(r"SECRET-\d+")


def masked(endpoint: str, body: dict) -> tuple[dict, list[str], list[str]]:
    """The walked copy (every SECRET-n replaced by [n]), the strings the function saw, what it could not read."""
    seen, unread = [], []

    def fn(t: str) -> str:
        seen.append(t)
        return MARK.sub(lambda m: f"[{m.group(0)[7:]}]", t)

    return texts.walk(endpoint, body, fn, unread.append), seen, unread


TOOL_ARGS = json.dumps({"to": "SECRET-3", "cc": ["SECRET-4"], "n": 1, "SECRET-99": True})


def chat_body() -> dict:
    return {"model": "SECRET-0-model", "temperature": 0.2,
            "tools": [{"type": "function", "function": {"name": "send", "description": "SECRET-90 kept"}}],
            "messages": [
                {"role": "system", "content": "SECRET-1"},
                {"role": "user", "name": "SECRET-91", "content": [{"type": "text", "text": "mail SECRET-2"},
                                                                    {"type": "image_url", "image_url": {"url": "x"}}]},
                {"role": "assistant", "content": None, "refusal": "SECRET-5",
                 "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "send", "arguments": TOOL_ARGS}},
                                {"id": "t2", "type": "function",
                                 "function": {"name": "noop", "arguments": '{ "spaced" : "as sent" }'}},
                                {"id": "t3", "type": "function", "function": {"name": "raw",
                                                                              "arguments": "not json SECRET-6"}}]},
                {"role": "assistant", "function_call": {"name": "old", "arguments": json.dumps({"a": "SECRET-7"})}},
                {"role": "tool", "tool_call_id": "t1", "content": [{"type": "text", "text": "sent to SECRET-8"}]},
                {"role": "assistant", "content": [{"type": "refusal", "refusal": "SECRET-9"}]}],
            "prediction": {"type": "content", "content": "SECRET-10"},
            "user": "SECRET-11", "metadata": {"who": "SECRET-12"}}


def messages_body() -> dict:
    return {"model": "m", "max_tokens": 64,
            "system": [{"type": "text", "text": "SECRET-1", "cache_control": {"type": "ephemeral"}}],
            "messages": [
                {"role": "user", "content": "SECRET-2"},
                {"role": "assistant", "content": [
                    {"type": "thinking", "thinking": "SECRET-80 signed", "signature": "sig"},
                    {"type": "tool_use", "id": "tu1", "name": "send", "input": {"to": ["SECRET-3"], "n": 2}}]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "SECRET-4"}]},
                    {"type": "tool_result", "tool_use_id": "tu2", "content": "SECRET-5"},
                    {"type": "document", "title": "SECRET-6", "context": "SECRET-7",
                     "source": {"type": "text", "media_type": "text/plain", "data": "SECRET-8"}},
                    {"type": "document", "source": {"type": "content",
                                                    "content": [{"type": "text", "text": "SECRET-9"}]}},
                    {"type": "search_result", "title": "SECRET-10", "source": "https://example.test",
                     "content": [{"type": "text", "text": "SECRET-11"}]},
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                    "data": "SECRET-81"}},
                    {"type": "container_upload", "file_id": "SECRET-82"}]}],
            "metadata": {"user_id": "SECRET-12"}}


def responses_body() -> dict:
    return {"model": "m", "instructions": "SECRET-1", "store": False,
            "input": [
                {"role": "user", "content": "SECRET-2"},
                {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "SECRET-3"},
                                                                 {"type": "input_image", "image_url": "data:x"}]},
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "SECRET-4",
                                                                      "annotations": []}]},
                {"type": "function_call", "call_id": "c1", "name": "send", "arguments": json.dumps({"to": "SECRET-5"})},
                {"type": "function_call_output", "call_id": "c1", "output": "SECRET-6"},
                {"type": "function_call_output", "call_id": "c2", "output": [{"type": "input_text", "text": "SECRET-7"}]},
                {"type": "reasoning", "id": "r1", "summary": [{"type": "summary_text", "text": "SECRET-8"}],
                 "encrypted_content": "SECRET-83"},
                {"type": "custom_tool_call", "input": "SECRET-84"}],
            "prompt": {"id": "p1", "variables": {"name": "SECRET-9", "doc": {"type": "input_text", "text": "SECRET-10"},
                                                 "pic": {"type": "input_image", "image_url": "data:y"}}},
            "user": "SECRET-11", "metadata": {"k": "SECRET-12"}}


def secrets(obj) -> set[str]:
    return set(MARK.findall(json.dumps(obj)))


def test_fy_txt_001_chat_completions():
    """FY-TXT-001: chat: system, user text parts, assistant refusals (field and part), tool calls' and the legacy
    function call's arguments (decoded, walked, encoded), tool results, the prediction, user and metadata are walked;
    the model, a message's name, tool definitions and argument keys are not; an image part is named as unread;
    arguments with nothing to change go out byte for byte; arguments that are not JSON are text."""
    body = chat_body()
    before = copy.deepcopy(body)
    out, seen, unread = masked("chat/completions", body)
    assert body == before                                       # never changed in place
    assert secrets(out) == {"SECRET-0", "SECRET-90", "SECRET-91", "SECRET-99"}
    calls = out["messages"][2]["tool_calls"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"to": "[3]", "cc": ["[4]"], "n": 1, "SECRET-99": True}
    assert calls[1]["function"]["arguments"] == '{ "spaced" : "as sent" }'
    assert calls[2]["function"]["arguments"] == "not json [6]"
    assert json.loads(out["messages"][3]["function_call"]["arguments"]) == {"a": "[7]"}
    assert out["messages"][1]["content"][1] == before["messages"][1]["content"][1]
    assert (out["prediction"]["content"], out["user"], out["metadata"]) == ("[10]", "[11]", {"who": "[12]"})
    assert unread == ["messages[1].content[1] (image_url)"]
    assert "SECRET-0-model" not in seen and "SECRET-90 kept" not in seen


def test_fy_txt_002_completions_and_embeddings():
    """FY-TXT-002: completions: the prompt (a string or a list), suffix, user, metadata; embeddings: the input (a
    string or a list) and user. Token ids are left and named."""
    out, _, unread = masked("completions", {"model": "m", "prompt": ["SECRET-1", "b"], "suffix": "SECRET-2",
                                            "user": "SECRET-3", "metadata": {"a": "SECRET-4"}})
    assert out == {"model": "m", "prompt": ["[1]", "b"], "suffix": "[2]", "user": "[3]", "metadata": {"a": "[4]"}}
    assert masked("completions", {"prompt": "SECRET-5"})[0] == {"prompt": "[5]"}
    out, _, unread = masked("embeddings", {"model": "m", "input": ["x SECRET-1", [1, 2, 3]], "user": "SECRET-2",
                                           "dimensions": 8})
    assert out == {"model": "m", "input": ["x [1]", [1, 2, 3]], "user": "[2]", "dimensions": 8}
    assert unread == ["input[1] (token ids)"]
    assert masked("embeddings", {"input": "SECRET-3"})[0] == {"input": "[3]"}
    assert masked("embeddings", {"input": [5, 6]})[2] == ["input[0] (token ids)", "input[1] (token ids)"]


@pytest.mark.parametrize("endpoint", ["messages", "messages/count_tokens"])
def test_fy_txt_003_messages(endpoint):
    """FY-TXT-003: Anthropic's Messages (and count_tokens): the system blocks, a string content, tool_use input, both
    forms of tool_result content, a document's text or content source, title and context, a search result's title and
    content, metadata.user_id. Thinking is left (signed); a base64 document and an unknown block are named."""
    body = messages_body()
    out, _, unread = masked(endpoint, body)
    assert secrets(out) == {"SECRET-80", "SECRET-81", "SECRET-82"}
    assert out["system"][0] == {"type": "text", "text": "[1]", "cache_control": {"type": "ephemeral"}}
    assert out["messages"][1]["content"][1]["input"] == {"to": ["[3]"], "n": 2}
    assert out["messages"][1]["content"][0] == body["messages"][1]["content"][0]
    assert unread == ["messages[2].content[5] (document, base64 source)", "messages[2].content[6] (container_upload)"]
    assert masked(endpoint, {"system": "SECRET-1", "messages": []})[0] == {"system": "[1]", "messages": []}


def test_fy_txt_004_responses():
    """FY-TXT-004: Responses: instructions, input as a string, message items with and without `type` (string content
    and text parts), function call arguments, both forms of function call output, a reasoning item's summary,
    prompt variables, user and metadata. Encrypted reasoning is left; an image part, an image variable and an unknown
    item are named."""
    out, _, unread = masked("responses", responses_body())
    assert secrets(out) == {"SECRET-83", "SECRET-84"}
    assert json.loads(out["input"][3]["arguments"]) == {"to": "[5]"}
    assert out["prompt"]["variables"]["doc"] == {"type": "input_text", "text": "[10]"}
    assert unread == ["input[1].content[1] (input_image)", "input[7] (custom_tool_call)",
                      "prompt.variables.pic (input_image)"]
    assert masked("responses", {"input": "SECRET-1"})[0] == {"input": "[1]"}


def test_fy_txt_005_unknown_endpoints_and_bad_functions_raise():
    """FY-TXT-005: an endpoint the walker does not know raises ValueError (a hook built on it fails, closed); a
    function that answers something other than a string raises TypeError; a body that is not an object is answered
    as it is."""
    with pytest.raises(ValueError, match="rerank"):
        texts.walk("rerank", {"query": "SECRET-1"}, str)
    with pytest.raises(TypeError):
        texts.walk("embeddings", {"input": "x"}, lambda t: None)
    assert texts.walk("embeddings", None, str) is None
    assert set(texts.ENDPOINTS) == {"chat/completions", "completions", "embeddings", "messages",
                                    "messages/count_tokens", "responses"}
