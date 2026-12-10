"""OpenAI's Responses API (1.6.7, #378): POST /v1/responses for chat models, passed through to local replicas and to
OpenAI and Azure OpenAI providers, stateless.
vLLM 0.32 (`vllm/entrypoints/openai/responses/api_router.py`) and llama.cpp 1.0.0 (`tools/server/server.cpp`, which
turns the request into a chat completion) serve the path themselves, so the gateway forwards the body as it came (only
`model` replaced, `store` set to false) and the answer as it comes, through the same steps as a chat request
(forgeyard/gateway/proxy.py). Errors keep OpenAI's shape. What differs, and lives here:

- Stateless (`check`): Forgeyard keeps no response, so `previous_response_id`, `conversation`, `background: true` and
  `item_reference` input items are refused (400 `response_state_not_supported`; the client sends the whole
  conversation as `input` each time, as Codex does). `store` is accepted and ignored: the engine or provider gets
  `store: false`, so a vLLM started with VLLM_ENABLE_RESPONSES_API_STORE keeps nothing either. `GET`/`DELETE /v1/responses/{id}`,
  `/cancel` and `/input_items` answer 404 `response_not_stored` (`elsewhere`).
- Tools: only `function` tools (400 `tool_type_not_supported` for built-in ones such as `web_search`, `file_search`,
  `code_interpreter`, `computer_use_preview`, `image_generation`, `mcp`: no local engine runs them, and llama.cpp
  would drop them without a word; OpenAI would run them on its side and bill for them, so they are refused for
  providers too). A request with function tools goes only to deployments that call tools
  (fit.fit_tools).
- `max_output_tokens` is the request's max_tokens (the key's tpm, the long-prompt estimate), and `instructions` count
  toward the estimate (fit.prompt_estimate).
- Images and files (`scan`): `input_image` and `input_file` parts, in a message's `content` and in a function call
  output's `output`, are counted so the route keeps to deployments that take them (fit.fit_route); an `image_url` that
  is an http(s) URL is fetched by the gateway through the media rules (forgeyard/gateway/media.py) and inlined as a
  data: URI; file ids, file URLs and any other part type are refused.
- A stream's usage is the `response` of its last event, `response.completed` (or `.incomplete`, `.failed`): input,
  output, `input_tokens_details.cached_tokens`, `output_tokens_details.reasoning_tokens` (quirks.read_usage). A stream
  that breaks off ends with an `error` event and a `response.failed` event (`ResponsesSSE`).
- Providers: only those of kind `openai` and `azure` (route.PROVIDER_KINDS), at their own `{base_url}/responses`
  (Azure OpenAI's v1 API: `https://<resource>.openai.azure.com/openai/v1/responses`, no api-version). The body goes as
  a chat request's does (quirks.outgoing: `model` replaced, engine extras and the provider model's drop list left out,
  `store: false` from `check`, so the provider keeps nothing either), with the provider's key as the kind sends it
  (quirks.auth_headers: Bearer, Azure's `api-key`), under the same rules as a chat request to a provider: the key's
  cloud setting, local tiers first, no images or files to providers (fit.fit_route), budgets, spilling. Its cost comes
  from the Responses usage (quirks.read_usage). Other kinds of provider are skipped; a model only they serve answers
  400 `endpoint_local_only` (`local_only`). Batches do not take the endpoint (batchfiles.URLS), nor does the
  Playground.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from forgeyard.gateway import media as gmedia
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.route import none_serve
from forgeyard.gateway.streaming import SSEFilter

ENDPOINT = "responses"
TOOL_TYPES = ("function",)       # what a local engine runs: the client's own functions
TEXT_PARTS = ("input_text", "output_text", "text", "refusal", "summary_text", "reasoning_text")
TERMINAL = ("response.completed", "response.incomplete", "response.failed")
WHOLE_INPUT = ("Forgeyard does not store responses: send the whole conversation as `input` with each request (the "
               "earlier input and output items, function calls and their outputs included).")
NOT_STORED = ("Forgeyard does not store responses, so there is none to retrieve, cancel or delete. Use the answer "
              "of POST /v1/responses as it comes (stream it for long answers).")


def _stateful(field: str) -> GatewayError:
    return GatewayError(400, "response_state_not_supported", f"`{field}` needs a stored response or conversation. "
                                                             + WHOLE_INPUT, param=field)


def check(parsed) -> None:
    """A Responses request, checked: nothing that needs stored state, function tools only. `store` becomes false and
    `max_output_tokens` the request's max_tokens."""
    obj = parsed.obj
    if obj is None:
        return
    for field in ("previous_response_id", "conversation"):
        if obj.get(field) not in (None, ""):
            raise _stateful(field)
    if obj.get("background") is True:
        raise GatewayError(400, "response_state_not_supported", "`background: true` needs a stored response to fetch "
                                                                "later, and Forgeyard does not store responses. Stream "
                                                                "the answer (`stream: true`) instead.", param="background")
    tools = obj.get("tools")
    if isinstance(tools, list):
        other = sorted({str(t.get("type"))[:40] for t in tools if isinstance(t, dict) and t.get("type") not in TOOL_TYPES})
        if other:
            raise GatewayError(400, "tool_type_not_supported", f"Tools of type {', '.join(other)} are built-in tools "
                                                               "that run at OpenAI; Forgeyard takes `function` tools "
                                                               "only (your program runs them), for local models and "
                                                               "providers alike.", param="tools")
    obj["store"] = False      # also when not sent: vLLM's default is true (a store it keeps only when told to)
    limit = obj.get("max_output_tokens")
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
        parsed.max_tokens = limit


def local_only(route, endpoint: str) -> None:
    """400 endpoint_local_only for a model only providers of other kinds than OpenAI and Azure OpenAI serve:
    /v1/responses reaches local deployments and those providers only (the other providers of a route are left out by
    route.allowed_tiers)."""
    if endpoint == ENDPOINT and none_serve(route, endpoint):
        raise GatewayError(400, "endpoint_local_only", f"{route.served_name!r} is served here only by providers that "
                                                       "do not take OpenAI's Responses API: /v1/responses reaches "
                                                       "local deployments and OpenAI and Azure OpenAI providers only. "
                                                       "Use /v1/chat/completions for this model.")


def elsewhere(method: str, rest: str) -> GatewayError:
    """The other paths under /v1/responses: a stored response's (retrieve, delete, cancel, input items) are 404
    response_not_stored; anything else is not offered."""
    parts = rest.strip("/").split("/")
    stored = (len(parts) == 1 and method in ("GET", "DELETE")) or \
        (len(parts) == 2 and (parts[1], method) in (("cancel", "POST"), ("input_items", "GET")))
    if stored and parts[0] not in ("", "input_tokens", "compact"):
        return GatewayError(404, "response_not_stored", NOT_STORED)
    return GatewayError(404, "unknown_endpoint", f"Forgeyard's gateway has no {method} /v1/responses/{rest[:80]}. It "
                                                 "serves POST /v1/responses only.")


def instructions_size(obj: Optional[dict]) -> int:
    """Bytes of the top-level `instructions`, for the prompt's token estimate."""
    text = (obj or {}).get("instructions")
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8")) if text is not None else 0


# ------------------------------------------------------------------ images and files
def _bad(message: str, code: str = "invalid_content_part") -> GatewayError:
    return GatewayError(400, code, message, param="input")


def _part(part: dict, media: gmedia.Media) -> None:
    ptype = part.get("type")
    if ptype in TEXT_PARTS:
        return
    if ptype == "input_image":
        url = part.get("image_url")
        url = url.get("url") if isinstance(url, dict) else url
        if not isinstance(url, str) or not url.strip():
            raise _bad("An input_image part needs `image_url`: an http(s) URL or a data: URI (file ids are not "
                       "supported).")
        part["image_url"] = url.strip()
        try:
            gmedia._place(part, part, "image_url", part["image_url"], "image", media)  # a URL is inlined, once fetched
        except GatewayError as e:
            e.param = "input"
            raise
        return
    if ptype == "input_file":
        data = part.get("file_data")
        if not isinstance(data, str) or data[:5].lower() != "data:" or not gmedia._DATA_RE.match(data[:300]):
            raise _bad("An input_file part needs its content as a base64 data: URI in `file_data` (file ids and file "
                       "URLs are not supported).", "invalid_media_data")
        media.files += 1
        media.data_bytes += len(data)
        return
    raise _bad(f"Content parts of type {str(ptype)[:40]!r} are not supported. Use input_text, input_image or "
               "input_file.")


def scan(obj: Optional[dict]) -> Optional[gmedia.Media]:
    """The images and files of a Responses request's `input` items, checked and counted, image URLs left to fetch;
    None when it has none. An `item_reference` item is refused (it names a stored item)."""
    items = (obj or {}).get("input")
    if not isinstance(items, list):
        return None
    media = gmedia.Media()
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "item_reference":
            raise _stateful("input")
        for key in ("content", "output"):
            parts = item.get(key)
            for part in parts if isinstance(parts, list) else []:
                if not isinstance(part, dict):
                    raise _bad("Each content part is an object with a 'type'.")
                _part(part, media)
    return media if media.items else None


# ------------------------------------------------------------------ streams
_SEQ = re.compile(rb'"sequence_number"\s*:\s*(\d+)')


class ResponsesSSE(SSEFilter):
    """A Responses stream, passed through as it comes. Its usage: the `response.usage` of its terminal event."""

    def __init__(self):
        super().__init__(False)
        self.response: dict = {}       # response.created's `response`, for the response.failed event of a broken stream
        self.seq: Optional[int] = None

    def _event(self, event: bytes) -> bytes:
        self.events += 1
        if b'"sequence_number"' in event and (m := _SEQ.search(event)):
            self.seq = int(m.group(1))
        if b'"response.created"' not in event and b'"usage"' not in event:
            return event
        data = b"".join(line[5:].lstrip() for line in event.splitlines() if line.startswith(b"data:"))
        try:
            obj = json.loads(data)
        except ValueError:
            return event
        response = obj.get("response") if isinstance(obj, dict) else None
        if not isinstance(response, dict):
            return event
        if obj.get("type") == "response.created":
            self.response = response
        elif obj.get("type") in TERMINAL and isinstance(response.get("usage"), dict):
            self.usage = response["usage"]
        return event

    def _next(self) -> int:
        self.seq = self.events if self.seq is None else self.seq + 1
        return self.seq

    def broken(self, source: str, error: str) -> bytes:
        message = f"{source} broke off ({error})."
        err = {"type": "error", "code": "upstream_stream_broken", "message": message, "param": None,
               "sequence_number": self._next()}
        failed = {**self.response, "object": "response", "status": "failed",
                  "error": {"code": "server_error", "message": message}}
        failed.setdefault("id", "resp_unknown")
        done = {"type": "response.failed", "sequence_number": self._next(), "response": failed}
        return (b"event: error\ndata: " + json.dumps(err).encode() + b"\n\n"
                + b"event: response.failed\ndata: " + json.dumps(done).encode() + b"\n\n")
