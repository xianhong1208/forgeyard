"""Anthropic's Messages API (1.6.7, #378): POST /v1/messages and /v1/messages/count_tokens for chat models, passed
through to local replicas and to Anthropic providers. vLLM 0.32 (`vllm/entrypoints/anthropic/api_router.py`) and llama.cpp 1.0.0
(`tools/server/server.cpp`) serve both paths themselves, so the gateway forwards the body as it came (only `model`
replaced) and the answer as it comes, through the same steps as a chat request (forgeyard/gateway/proxy.py). What
differs, and lives here:

- The key may come as `x-api-key` (Anthropic's SDKs, Claude Code) as well as `Authorization: Bearer`, on these paths
  only (`authorization`).
- Errors have Anthropic's shape, `{"type": "error", "error": {"type", "message"}}`, with Forgeyard's own `code` (and
  `param`, and any extra fields) kept inside `error` (`shaped`); an engine's error in OpenAI's shape (llama.cpp's) is
  rewritten the same way.
- Images: `image` blocks, also inside a `tool_result`, are counted so the route keeps to deployments that take that
  many images (fit.fit_route). A base64 source passes as it came (its media type checked); an http(s) URL is fetched
  by the gateway through the media rules (forgeyard/gateway/media.py) and inlined as a data: URI, because an engine
  must never fetch a URL from a request; any other source or scheme is refused (`scan`).
- A stream's usage is the input tokens of `message_start` (llama.cpp and Anthropic report them only there) and what
  `message_delta` reports at the end; a stream that breaks off ends with an Anthropic `error` event (`MessagesSSE`).
- Providers: only those of kind `anthropic` (route.PROVIDER_KINDS), whose base URL is Anthropic's own API, so the
  request reaches Anthropic's /v1/messages and keeps prompt caching and thinking. It goes as it came (only `model`
  replaced, and the provider model's own drop list left out) under the same rules as a chat request to a provider:
  the key's cloud setting, local tiers first, no media to providers (fit.fit_route), budgets, spilling. Its headers
  (`provider_headers`) are the provider's key as `x-api-key` and the client's `anthropic-version` (2023-06-01 when
  it sends none) and `anthropic-beta` (added to the provider's own); never the client's Forgeyard key or another of
  its headers. Its cost comes
  from Anthropic's usage, cache reads and writes included (quirks.read_usage); `count_tokens` is free at Anthropic,
  so it reserves nothing and costs nothing. Other kinds of provider are skipped; a model only they serve answers 400
  `endpoint_local_only` (`local_only`). Batches do not take these endpoints (batchfiles.URLS).
- `count_tokens` answers `{"input_tokens": n}` without `usage`: it is logged and counted as a request with 0 tokens.
"""

from __future__ import annotations

import json
from typing import Optional

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from forgeyard.gateway import media as gmedia
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.route import serves
from forgeyard.gateway.streaming import SSEFilter

ENDPOINTS = ("messages", "messages/count_tokens")
COUNT = "messages/count_tokens"
VERSION = "2023-06-01"      # anthropic-version to Anthropic when the client sends none
# HTTP status -> Anthropic's error type (its errors page); anything else of 500 and above is api_error.
TYPES = {400: "invalid_request_error", 401: "authentication_error", 402: "billing_error", 403: "permission_error",
         404: "not_found_error", 409: "invalid_request_error", 413: "request_too_large", 421: "invalid_request_error",
         429: "rate_limit_error", 504: "timeout_error", 529: "overloaded_error"}
MISSING_KEY = "Send your Forgeyard API key as 'x-api-key: fyk_…' or 'Authorization: Bearer fyk_…'."


def authorization(headers: Headers) -> Optional[str]:
    """The key as an `Authorization` header: that header when it is there, else `x-api-key` as a bearer key."""
    given = headers.get("authorization")
    if given:
        return given
    key = (headers.get("x-api-key") or "").strip()
    return f"Bearer {key}" if key else None


def error_type(status: int) -> str:
    return TYPES.get(status, "api_error" if status >= 500 else "invalid_request_error")


def shaped(response: Response) -> Response:
    """An error answer (400 and above) in Anthropic's shape; anything else, or an answer already in it, as it is."""
    body = getattr(response, "body", None)      # a stream has none (and is always a 200)
    if response.status_code < 400 or not body:
        return response
    try:
        obj = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return response
    if not isinstance(obj, dict) or obj.get("type") == "error" or "error" not in obj:
        return response
    err = obj["error"]
    inner = {k: v for k, v in err.items() if v is not None} if isinstance(err, dict) else {"message": str(err)}
    inner.pop("type", None)
    out = {"type": "error", "error": {"type": error_type(response.status_code),
                                      "message": str(inner.pop("message", "")), **inner}}
    headers = {k: v for k, v in response.headers.items() if k.lower() not in ("content-length", "content-type")}
    return JSONResponse(out, status_code=response.status_code, headers=headers or None)


def local_only(route, endpoint: str) -> None:
    """400 endpoint_local_only for a model only providers of other kinds than Anthropic serve: these endpoints reach
    local deployments and Anthropic providers only (the other providers of a route are left out by
    route.allowed_tiers)."""
    if endpoint not in ENDPOINTS or any(t.locals for t in route.tiers):
        return
    clouds = [c for t in route.tiers for c in t.clouds]
    if clouds and not any(serves(c, endpoint) for c in clouds):
        raise GatewayError(400, "endpoint_local_only", f"{route.served_name!r} is served here only by providers that "
                                                       f"do not take Anthropic's Messages API: /v1/{endpoint} reaches "
                                                       "local deployments and Anthropic providers only. Use "
                                                       "/v1/chat/completions for this model.")


def provider_headers(given: Headers, configured: Optional[dict], api_key: Optional[str]) -> dict[str, str]:
    """The headers for Anthropic's own /v1/messages: the provider's extra headers, the client's `anthropic-version`
    (VERSION when it sends none; a provider may not set it), `anthropic-beta` as the client's values added to the
    provider's, and the provider's key as `x-api-key`. Nothing else of the client's (its Forgeyard key, cookies) is
    passed on."""
    out = {k: str(v) for k, v in (configured or {}).items() if k.lower() != "anthropic-beta"}
    betas = [v for k, v in (configured or {}).items() if k.lower() == "anthropic-beta"] + given.getlist("anthropic-beta")
    betas = list(dict.fromkeys(b.strip() for v in betas for b in str(v).split(",") if b.strip()))
    if betas:
        out["anthropic-beta"] = ",".join(betas)
    out["anthropic-version"] = (given.get("anthropic-version") or "").strip() or VERSION
    if api_key:
        out["x-api-key"] = api_key
    return out


# ------------------------------------------------------------------ images
def _bad(message: str, code: str = "invalid_content_part") -> GatewayError:
    return GatewayError(400, code, message, param="messages")


def _image(block: dict, media: gmedia.Media) -> None:
    source = block.get("source")
    kind = source.get("type") if isinstance(source, dict) else None
    if kind == "base64":
        mime, data = source.get("media_type"), source.get("data")
        if not isinstance(mime, str) or not mime.lower().startswith("image/") or not isinstance(data, str):
            raise _bad("An image block's base64 source needs an image media_type and its data.", "invalid_media_data")
        media.data_bytes += len(data)
    elif kind == "url":
        url = source.get("url")
        if not isinstance(url, str) or not url.strip():
            raise _bad("An image block's url source needs its URL.")
        url = source["url"] = url.strip()
        if gmedia._classify(url, "image") == "fetch":     # refuses any scheme but data:, http: and https:
            media.fetch.append(gmedia.Fetch(part=source, kind="image", url=url))   # inlined into source["url"]
        else:
            media.data_bytes += len(url)
    else:
        raise _bad("An image block's source is base64 or url (file ids are not supported).")
    media.counts["image"] += 1


def scan(obj: Optional[dict]) -> Optional[gmedia.Media]:
    """The images of a Messages request (in `messages[].content[]`, and in a `tool_result`'s content), checked and
    counted, URLs left to fetch; None when it has none."""
    media = gmedia.Media()
    messages = (obj or {}).get("messages")
    for msg in messages if isinstance(messages, list) else []:
        blocks = msg.get("content") if isinstance(msg, dict) else None
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "image":
                _image(block, media)
            elif block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                for inner in block["content"]:
                    if isinstance(inner, dict) and inner.get("type") == "image":
                        _image(inner, media)
    return media if media.items else None


def system_size(obj: Optional[dict]) -> int:
    """Bytes of the top-level `system` prompt (a string or text blocks), for the prompt's token estimate."""
    system = (obj or {}).get("system")
    return len(json.dumps(system, ensure_ascii=False).encode("utf-8")) if system is not None else 0


# ------------------------------------------------------------------ streams
class MessagesSSE(SSEFilter):
    """A Messages stream, passed through as it comes. Its usage: `message_start`'s (the input tokens) with what
    `message_delta` reports over it (the output tokens; vLLM repeats the input tokens there, llama.cpp does not)."""

    def __init__(self):
        super().__init__(False)
        self.started: dict = {}
        self.ended: dict = {}

    def _event(self, event: bytes) -> bytes:
        self.events += 1
        if b'"usage"' not in event:
            return event
        data = b"".join(line[5:].lstrip() for line in event.splitlines() if line.startswith(b"data:"))
        try:
            obj = json.loads(data)
        except ValueError:
            return event
        if not isinstance(obj, dict):
            return event
        if obj.get("type") == "message_start" and isinstance(obj.get("message"), dict):
            usage = obj["message"].get("usage")
            self.started = usage if isinstance(usage, dict) else self.started
        elif obj.get("type") == "message_delta" and isinstance(obj.get("usage"), dict):
            self.ended = obj["usage"]
        self.usage = {**self.started, **{k: v for k, v in self.ended.items() if v}} or None
        return event

    def broken(self, source: str, error: str) -> bytes:
        err = {"type": "error", "error": {"type": "api_error", "message": f"{source} broke off ({error}).",
                                          "code": "upstream_stream_broken"}}
        return b"event: error\ndata: " + json.dumps(err).encode() + b"\n\n"
