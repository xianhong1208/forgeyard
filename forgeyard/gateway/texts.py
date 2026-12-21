"""The text of a request that goes to a provider (1.7.0, #193): `walk(endpoint, obj, fn)` calls `fn` on every string
of a request body that carries what a person or a program wrote (a message, a tool call's arguments, a tool's
result, `user`), for the five body shapes a provider is sent, and answers a rewritten copy. Part of the extension
interface (forgeyard/extensions.py), like `requestlog.rows_after`: an extension that masks what leaves your network
(the `cloud_body` hook) uses it instead of parsing five body formats, and a new endpoint is added here, with its
tests.

| Endpoint | Strings passed to `fn` |
|---|---|
| `chat/completions` | `messages[].content` (a string, or its `text` and `refusal` parts), `messages[].refusal`, the strings inside `messages[].tool_calls[].function.arguments` and `messages[].function_call.arguments`, `prediction.content`, `user`, `metadata` values |
| `completions` | `prompt` (a string or a list of strings), `suffix`, `user`, `metadata` values |
| `embeddings` | `input` (a string or a list of strings), `user` |
| `messages`, `messages/count_tokens` | `system` (a string or text blocks), `messages[].content` (a string, or blocks: `text`, the strings inside `tool_use.input`, `tool_result.content`, a `document`'s text source, `title` and `context`, a `search_result`'s content and title), `metadata.user_id` |
| `responses` | `instructions`, `input` (a string, or items: a message's content and its text parts, the strings inside a `function_call`'s `arguments`, a `function_call_output`'s `output`, a `reasoning` item's summary and text), `prompt.variables` values, `user`, `metadata` values |

Arguments that are a JSON string (a chat tool call's, a Responses function call's) are decoded and their strings
walked, then encoded again only when one of them changed, so a placeholder never breaks the JSON and an unchanged
call goes out byte for byte. Keys, numbers, model names and tool definitions (`tools`, the developer's text) are not
walked. Thinking blocks are left as they are: they are signed by the provider that wrote them.

What the walker cannot read it leaves as it is and, when `opaque` is given, names with `opaque(where)`: an image,
audio or file part, a `document` with a base64 or URL source, token ids instead of text, a part or block of a type it
does not know. An extension that must not send what it could not check refuses or keeps such a request local.
Images, audio and files never reach a provider today (forgeyard/gateway/fit.py), so in practice the callback names
documents, token ids and new types.

`obj` is never changed. An endpoint the walker does not know raises `ValueError`: a hook built on it then fails, and
the gateway does not send the request to that provider (the cloud_body hook fails closed)."""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

ENDPOINTS = ("chat/completions", "completions", "embeddings", "messages", "messages/count_tokens", "responses")
CHAT_TEXT_PARTS = ("text", "refusal")
# Responses content parts that hold text (responses.TEXT_PARTS)
RESPONSES_TEXT_PARTS = ("input_text", "output_text", "text", "refusal", "summary_text", "reasoning_text")
MESSAGES_LEFT = ("thinking", "redacted_thinking")   # signed by the provider that wrote them

Fn = Callable[[str], str]
Opaque = Optional[Callable[[str], None]]


def walk(endpoint: str, obj: Any, fn: Fn, opaque: Opaque = None) -> Any:
    """A copy of `obj` with `fn` applied to every string the table above names for `endpoint`."""
    if endpoint not in ENDPOINTS:
        raise ValueError(f"texts.walk does not know the endpoint {endpoint!r}")
    if not isinstance(obj, dict):
        return obj
    return _Walker(fn, opaque).body(endpoint, obj)


class _Walker:
    def __init__(self, fn: Fn, opaque: Opaque):
        self.fn = fn
        self.opaque = opaque

    def text(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        out = self.fn(value)
        if not isinstance(out, str):
            raise TypeError(f"the text function answered {type(out).__name__}, not a string")
        return out

    def unread(self, where: str) -> None:
        if self.opaque is not None:
            self.opaque(where)

    def deep(self, value: Any) -> Any:
        """Every string inside a JSON value (dict values and list items, never keys)."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self.deep(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.deep(v) for v in value]
        return value

    def json_string(self, value: Any) -> Any:
        """Arguments sent as a JSON string: the strings inside, encoded again only when one changed; a string that is
        not JSON is text."""
        if not isinstance(value, str):
            return self.deep(value)
        try:
            decoded = json.loads(value)
        except ValueError:
            return self.text(value)
        walked = self.deep(decoded)
        return value if walked == decoded else json.dumps(walked, ensure_ascii=False)

    def values(self, value: Any) -> Any:
        """A metadata object: its string values."""
        if not isinstance(value, dict):
            return value
        return {k: self.text(v) for k, v in value.items()}

    def strings(self, value: Any, where: str) -> Any:
        """A string or a list of strings (a prompt, an embedding input); token ids are named, not read."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            out = []
            for i, item in enumerate(value):
                if isinstance(item, str):
                    out.append(self.text(item))
                else:
                    if item is not None:
                        self.unread(f"{where}[{i}] (token ids)")
                    out.append(item)
            return out
        return value

    def fields(self, obj: dict, names: dict[str, Callable[[Any], Any]]) -> dict:
        out = dict(obj)
        for name, how in names.items():
            if name in out:
                out[name] = how(out[name])
        return out

    # ------------------------------------------------------------------ the shapes
    def body(self, endpoint: str, obj: dict) -> dict:
        common = {"user": self.text, "metadata": self.values}
        if endpoint == "chat/completions":
            return self.fields(obj, {"messages": self.chat_messages, "prediction": self.prediction, **common})
        if endpoint == "completions":
            return self.fields(obj, {"prompt": lambda v: self.strings(v, "prompt"), "suffix": self.text, **common})
        if endpoint == "embeddings":
            return self.fields(obj, {"input": lambda v: self.strings(v, "input"), "user": self.text})
        if endpoint == "responses":
            return self.fields(obj, {"instructions": self.responses_input, "input": self.responses_input,
                                     "prompt": self.prompt, **common})
        # messages, messages/count_tokens
        return self.fields(obj, {"system": lambda v: self.blocks(v, "system"), "messages": self.anthropic_messages,
                                 "metadata": lambda v: self.fields(v, {"user_id": self.text})
                                 if isinstance(v, dict) else v})

    # chat/completions
    def chat_messages(self, messages: Any) -> Any:
        if not isinstance(messages, list):
            return messages
        out = []
        for i, m in enumerate(messages):
            if not isinstance(m, dict):
                out.append(m)
                continue
            m = self.fields(m, {"content": lambda v, i=i: self.chat_content(v, f"messages[{i}].content"),
                                "refusal": self.text, "tool_calls": self.tool_calls,
                                "function_call": lambda v: self.fields(v, {"arguments": self.json_string})
                                if isinstance(v, dict) else v})
            out.append(m)
        return out

    def chat_content(self, content: Any, where: str) -> Any:
        if isinstance(content, str):
            return self.text(content)
        if not isinstance(content, list):
            return content
        out = []
        for j, part in enumerate(content):
            if isinstance(part, dict) and part.get("type") in CHAT_TEXT_PARTS:
                key = part["type"]
                out.append(self.fields(part, {key: self.text}))
            else:
                self.unread(f"{where}[{j}] ({part.get('type') if isinstance(part, dict) else type(part).__name__})")
                out.append(part)
        return out

    def tool_calls(self, calls: Any) -> Any:
        if not isinstance(calls, list):
            return calls
        out = []
        for call in calls:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict):
                call = {**call, "function": self.fields(fn, {"arguments": self.json_string})}
            out.append(call)
        return out

    def prediction(self, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return self.fields(value, {"content": lambda v: self.chat_content(v, "prediction.content")})

    # messages
    def anthropic_messages(self, messages: Any) -> Any:
        if not isinstance(messages, list):
            return messages
        return [self.fields(m, {"content": lambda v, i=i: self.blocks(v, f"messages[{i}].content")})
                if isinstance(m, dict) else m for i, m in enumerate(messages)]

    def blocks(self, content: Any, where: str) -> Any:
        if isinstance(content, str):
            return self.text(content)
        if not isinstance(content, list):
            return content
        return [self.block(b, f"{where}[{j}]") for j, b in enumerate(content)]

    def block(self, b: Any, where: str) -> Any:
        if not isinstance(b, dict):
            self.unread(f"{where} ({type(b).__name__})")
            return b
        kind = b.get("type")
        if kind == "text":
            return self.fields(b, {"text": self.text})
        if kind == "tool_use":
            return self.fields(b, {"input": self.deep})
        if kind == "tool_result":
            return self.fields(b, {"content": lambda v: self.blocks(v, f"{where}.content")})
        if kind == "search_result":
            return self.fields(b, {"title": self.text, "content": lambda v: self.blocks(v, f"{where}.content")})
        if kind == "document":
            b = self.fields(b, {"title": self.text, "context": self.text})
            source = b.get("source")
            stype = source.get("type") if isinstance(source, dict) else None
            if stype == "text":
                return {**b, "source": self.fields(source, {"data": self.text})}
            if stype == "content":
                return {**b, "source": self.fields(source, {"content": lambda v: self.blocks(v, f"{where}.source")})}
            self.unread(f"{where} (document, {stype} source)")
            return b
        if kind in MESSAGES_LEFT:
            return b
        self.unread(f"{where} ({kind})")
        return b

    # responses
    def responses_input(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if not isinstance(value, list):
            return value
        return [self.item(item, f"input[{i}]") for i, item in enumerate(value)]

    def item(self, item: Any, where: str) -> Any:
        if not isinstance(item, dict):
            return item
        kind = item.get("type")
        if kind == "message" or (kind is None and "role" in item):
            return self.fields(item, {"content": lambda v: self.parts(v, f"{where}.content")})
        if kind == "function_call":
            return self.fields(item, {"arguments": self.json_string})
        if kind == "function_call_output":
            return self.fields(item, {"output": lambda v: self.parts(v, f"{where}.output")})
        if kind == "reasoning":
            return self.fields(item, {"summary": lambda v: self.parts(v, f"{where}.summary"),
                                      "content": lambda v: self.parts(v, f"{where}.content")})
        self.unread(f"{where} ({kind})")
        return item

    def parts(self, value: Any, where: str) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if not isinstance(value, list):
            return value
        out = []
        for j, part in enumerate(value):
            if isinstance(part, dict) and part.get("type") in RESPONSES_TEXT_PARTS:
                out.append(self.fields(part, {"text": self.text}))
            else:
                self.unread(f"{where}[{j}] ({part.get('type') if isinstance(part, dict) else type(part).__name__})")
                out.append(part)
        return out

    def prompt(self, value: Any) -> Any:
        """A Responses prompt template's variables: strings, or input_text parts."""
        if not isinstance(value, dict) or not isinstance(value.get("variables"), dict):
            return value
        variables = {}
        for k, v in value["variables"].items():
            if isinstance(v, str):
                variables[k] = self.text(v)
            elif isinstance(v, dict) and v.get("type") in RESPONSES_TEXT_PARTS:
                variables[k] = self.fields(v, {"text": self.text})
            else:
                self.unread(f"prompt.variables.{k} ({v.get('type') if isinstance(v, dict) else type(v).__name__})")
                variables[k] = v
        return {**value, "variables": variables}
