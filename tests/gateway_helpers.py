"""Shared pieces for the gateway tests: a fake OpenAI-compatible engine that checks its internal key
and records what reached it, deployments whose replicas point at such engines, API keys, and a real
uvicorn server for what TestClient cannot show (a client that goes away mid-stream)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from fastapi.testclient import TestClient
from sqlalchemy import select

from forgeyard.db import Replica, Workload, new_session
from forgeyard.gateway.balancer import balancer
from forgeyard.gateway.limits import key_limiter
from forgeyard.gateway.usage import recorder

USAGE = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}


class FakeEngine:
    """http://127.0.0.1:<port>, answering like vLLM / llama-server / speaches. With `secret`, every
    /v1 path needs `Authorization: Bearer <secret>` (401 otherwise), like those engines with their
    API key set."""

    def __init__(self, name: str, secret: Optional[str] = "engine-secret", *, chunks: int = 3, delay: float = 0.0,
                 hold: float = 0.0, usage: Optional[dict] = None):
        self.name = name
        self.secret = secret
        self.chunks = chunks
        self.delay = delay          # between streamed chunks
        self.hold = hold            # before a non-streamed answer
        # Set to a threading.Event: a non-streamed answer waits until the test sets it (at most 30 s),
        # so a test can hold a replica busy for exactly as long as it needs, not a guessed time.
        self.gate: Optional[threading.Event] = None
        self.held: list[dict] = []  # the body of each non-streamed request held at its gate, once it waits there
        self.usage = usage or USAGE
        self.status: Optional[int] = None   # answer every request with this status instead
        self.retry_after: Optional[str] = None  # sent with `status`
        self.error_message = "engine says no"   # the message of that answer (1.6.3: an engine may repeat the prompt)
        self.cut_after: Optional[int] = None  # a stream breaks off after this many chunks (1.2)
        self.first_delay = 0.0      # a stream's headers go out at once, its first chunk after this (1.4.5)
        self.gate_streams = False   # `gate` holds streams too, before their headers (1.4.5)
        # Set to a threading.Event: a stream's headers go out at once and its first chunk waits until the test sets it
        # (at most 30 s), so "no first chunk in time" does not depend on how fast the machine is (#226).
        self.first_gate: Optional[threading.Event] = None
        # /v1/messages (1.6.7, #378): answer in vLLM 0.32's shapes ("vllm": message_delta repeats the input tokens) or
        # llama.cpp 1.0.0's ("llama": input tokens only in message_start, cache reads apart), from their source.
        self.anthropic = "vllm"
        # Set: /v1/messages answers these bytes as they are, a stream (`stream: true`) the first, a plain answer the
        # second (the shapes an engine was captured sending, tests/data/messages_usage).
        self.messages_replay: Optional[tuple[bytes, bytes]] = None
        # /v1/responses (1.6.7, #378): answer in vLLM 0.32's shapes ("vllm": the whole response object, sequence numbers,
        # cached and reasoning tokens in the details) or llama.cpp 1.0.0's ("llama": a short object, no sequence
        # numbers, cached tokens only), from their source (vllm/entrypoints/openai/responses/{protocol,serving,
        # streaming_events}.py at v0.32.0; tools/server/server-task.cpp at b12359).
        self.responses = "vllm"
        self.seen: list[dict] = []
        self.refused = 0
        self.disconnects = 0
        self.finished_streams = 0
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, status, obj, headers=None):
                body = json.dumps(obj).encode()
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/health":
                    return self._json(200, {})
                self._json(404, {"error": "not found"})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                auth = self.headers.get("Authorization")
                entry = {"path": self.path, "auth": auth, "headers": dict(self.headers), "raw": raw, "at": time.monotonic()}
                try:
                    entry["body"] = json.loads(raw)
                except ValueError:
                    entry["body"] = None
                engine.seen.append(entry)
                if engine.secret and auth != f"Bearer {engine.secret}":
                    engine.refused += 1
                    return self._json(401, {"error": "Unauthorized"})
                if engine.status:
                    return self._json(engine.status, {"error": {"message": engine.error_message, "type": "BadRequestError",
                                                                "code": engine.status}},
                                      {"Retry-After": engine.retry_after} if engine.retry_after else None)
                body = entry["body"] or {}
                if self.path == "/v1/responses":
                    return self._responses_stream(body) if body.get("stream") else \
                        self._json(200, engine.response_object(body, "completed"))
                if self.path == "/v1/messages/count_tokens":
                    return self._json(200, {"input_tokens": engine.usage["prompt_tokens"]})
                if self.path == "/v1/messages" and body.get("stream"):
                    return self._messages_stream(body)
                if self.path == "/v1/chat/completions" and body.get("stream"):
                    if engine.gate is not None and engine.gate_streams:
                        engine.gate.wait(30)   # not even the headers until the test opens it (1.4.5)
                    return self._stream(body)
                gate = engine.gate      # read once: a test may give later requests another gate
                if gate is not None:
                    engine.held.append(body)
                    gate.wait(30)
                if engine.hold:
                    time.sleep(engine.hold)
                if self.path in ("/v1/chat/completions", "/v1/completions"):
                    return self._json(200, {"id": "c1", "object": "chat.completion", "created": 1, "model": body.get("model"),
                                            "choices": [{"index": 0, "finish_reason": "stop",
                                                         "message": {"role": "assistant",
                                                                     "content": f"hello from {engine.name}"}}],
                                            "usage": engine.usage})
                if self.path == "/v1/messages" and engine.messages_replay is not None:
                    return self._json(200, json.loads(engine.messages_replay[1]))
                if self.path == "/v1/messages":
                    return self._json(200, {"id": "msg-1", "type": "message", "role": "assistant",
                                            "content": engine.blocks(body), "model": body.get("model"),
                                            "stop_reason": "tool_use" if body.get("tools") else "end_turn",
                                            "stop_sequence": None, "usage": engine.anthropic_usage()})
                if self.path == "/v1/embeddings":
                    return self._json(200, {"object": "list", "model": body.get("model"),
                                            "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}],
                                            "usage": {"prompt_tokens": 4, "total_tokens": 4}})
                if self.path in ("/v1/rerank", "/v1/score"):
                    return self._json(200, {"id": "r1", "model": body.get("model"), "usage": {"total_tokens": 12},
                                            "results": [{"index": 0, "relevance_score": 0.98},
                                                        {"index": 1, "relevance_score": 0.1}]})
                if self.path == "/classify":
                    # vLLM's /classify (1.4.4): no /v1; the most likely label and every label's probability.
                    texts = body.get("input")
                    texts = [texts] if isinstance(texts, str) else list(texts or [])
                    data = [{"index": i, "label": "positive" if "love" in t else "negative",
                             "probs": [0.1, 0.9] if "love" in t else [0.8, 0.2], "num_classes": 2}
                            for i, t in enumerate(texts)]
                    n = sum(len(t.split()) + 2 for t in texts)
                    return self._json(200, {"id": "classify-1", "object": "list", "created": 1, "model": body.get("model"),
                                            "data": data, "usage": {"prompt_tokens": n, "total_tokens": n,
                                                                    "completion_tokens": 0, "prompt_tokens_details": None}})
                if self.path == "/v1/audio/transcriptions":
                    return self._json(200, {"text": "And so my fellow Americans, ask not."})
                self._json(404, {"error": "not found"})

            def _stream(self, body):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                if engine.cut_after is not None:
                    # Promise more than is sent, then hang up: the client sees a broken answer.
                    self.send_header("Content-Length", "1000000")
                self.end_headers()
                usage_asked = (body.get("stream_options") or {}).get("include_usage") is True
                try:
                    if engine.first_delay:
                        self.wfile.flush()
                        time.sleep(engine.first_delay)
                    if engine.first_gate is not None:
                        self.wfile.flush()
                        engine.first_gate.wait(30)
                    for i in range(engine.chunks):
                        if engine.cut_after is not None and i == engine.cut_after:
                            self.wfile.flush()
                            self.close_connection = True
                            return
                        chunk = {"id": "c1", "object": "chat.completion.chunk", "model": body.get("model"),
                                 "choices": [{"index": 0, "delta": {"content": f"t{i} "}, "finish_reason": None}]}
                        self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                        self.wfile.flush()
                        if engine.delay:
                            time.sleep(engine.delay)
                    last = {"id": "c1", "object": "chat.completion.chunk", "model": body.get("model"),
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                    self.wfile.write(b"data: " + json.dumps(last).encode() + b"\n\n")
                    if usage_asked:
                        u = {"id": "c1", "object": "chat.completion.chunk", "model": body.get("model"), "choices": [],
                             "usage": engine.usage}
                        self.wfile.write(b"data: " + json.dumps(u).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    engine.finished_streams += 1
                except (BrokenPipeError, ConnectionResetError):
                    engine.disconnects += 1

            def _event(self, name: str, obj: dict) -> None:
                self.wfile.write(f"event: {name}\ndata: ".encode() + json.dumps(obj).encode() + b"\n\n")
                self.wfile.flush()

            def _messages_stream(self, body):
                """vLLM's or llama.cpp's Messages stream: message_start, a text block in `chunks` deltas (or a tool_use
                block when the request has tools), message_delta with the usage, message_stop."""
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                if engine.messages_replay is not None:
                    self.end_headers()
                    self.wfile.write(engine.messages_replay[0])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                if engine.cut_after is not None:
                    self.send_header("Content-Length", "1000000")
                self.end_headers()
                u = engine.anthropic_usage()
                start = {**u, "output_tokens": 0}
                ended = u if engine.anthropic == "vllm" else {"output_tokens": u["output_tokens"]}
                try:
                    self._event("message_start", {"type": "message_start", "message": {
                        "id": "msg-1", "type": "message", "role": "assistant", "content": [], "model": body.get("model"),
                        "stop_reason": None, "stop_sequence": None, "usage": start}})
                    if body.get("tools"):
                        block = engine.blocks(body)[0]
                        self._event("content_block_start", {"type": "content_block_start", "index": 0,
                                                            "content_block": {**block, "input": {}}})
                        self._event("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {
                            "type": "input_json_delta", "partial_json": json.dumps(block["input"])}})
                    else:
                        self._event("content_block_start", {"type": "content_block_start", "index": 0,
                                                            "content_block": {"type": "text", "text": ""}})
                        for i in range(engine.chunks):
                            if engine.cut_after is not None and i == engine.cut_after:
                                self.close_connection = True
                                return
                            self._event("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                                "delta": {"type": "text_delta", "text": f"t{i} "}})
                            if engine.delay:
                                time.sleep(engine.delay)
                    self._event("content_block_stop", {"type": "content_block_stop", "index": 0})
                    self._event("message_delta", {"type": "message_delta", "delta": {
                        "stop_reason": "tool_use" if body.get("tools") else "end_turn", "stop_sequence": None},
                        "usage": ended})
                    self._event("message_stop", {"type": "message_stop"})
                    engine.finished_streams += 1
                except (BrokenPipeError, ConnectionResetError):
                    engine.disconnects += 1

            def _responses_stream(self, body):
                """vLLM's or llama.cpp's Responses stream: response.created and .in_progress, a message item whose
                text comes in `chunks` deltas (or a function_call item when the request has tools), the .done events,
                response.completed with the usage."""
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                if engine.cut_after is not None:
                    self.send_header("Content-Length", "1000000")
                self.end_headers()
                vllm = engine.responses == "vllm"
                seq = iter(range(1000))

                def ev(obj: dict) -> None:
                    self._event(obj["type"], {**obj, "sequence_number": next(seq)} if vllm else obj)

                final = engine.response_object(body, "completed")
                started = {**final, "status": "in_progress", "output": [], "usage": None} if vllm else \
                    {"id": final["id"], "object": "response", "status": "in_progress"}
                item = final["output"][0]
                try:
                    ev({"type": "response.created", "response": started})
                    ev({"type": "response.in_progress", "response": started})
                    if item["type"] == "function_call":
                        ev({"type": "response.output_item.added", "output_index": 0,
                            "item": {**item, "arguments": "", "status": "in_progress"}})
                        ev({"type": "response.function_call_arguments.delta", "item_id": item["id"], "output_index": 0,
                            "delta": item["arguments"]})
                        if vllm:
                            ev({"type": "response.function_call_arguments.done", "item_id": item["id"],
                                "output_index": 0, "arguments": item["arguments"], "name": item["name"]})
                    else:
                        ev({"type": "response.output_item.added", "output_index": 0,
                            "item": {**item, "content": [], "status": "in_progress"}})
                        ev({"type": "response.content_part.added", "item_id": item["id"], "output_index": 0,
                            "content_index": 0, "part": {"type": "output_text", "text": "", "annotations": []}})
                        for i in range(engine.chunks):
                            if engine.cut_after is not None and i == engine.cut_after:
                                self.close_connection = True
                                return
                            ev({"type": "response.output_text.delta", "item_id": item["id"], "output_index": 0,
                                "content_index": 0, "delta": f"t{i} "})
                            if engine.delay:
                                time.sleep(engine.delay)
                        ev({"type": "response.output_text.done", "item_id": item["id"], "output_index": 0,
                            "content_index": 0, "text": item["content"][0]["text"]})
                        ev({"type": "response.content_part.done", "item_id": item["id"], "output_index": 0,
                            "content_index": 0, "part": item["content"][0]})
                    ev({"type": "response.output_item.done", "output_index": 0, "item": item})
                    ev({"type": "response.completed", "response": final})
                    engine.finished_streams += 1
                except (BrokenPipeError, ConnectionResetError):
                    engine.disconnects += 1

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def anthropic_usage(self) -> dict:
        """The Messages usage of `usage`: vLLM's input and output tokens, or llama.cpp's with 4 of the input tokens read
        from its cache (`input_tokens` then leaves them out)."""
        prompt, completion = self.usage["prompt_tokens"], self.usage["completion_tokens"]
        if self.anthropic == "vllm":
            return {"input_tokens": prompt, "output_tokens": completion}
        return {"cache_read_input_tokens": 4, "input_tokens": prompt - 4, "output_tokens": completion}

    def response_object(self, body: dict, status: str) -> dict:
        """A Responses answer for `body`: a function_call item for the first tool when the request has tools, else a
        message whose text is the stream's deltas joined; usage from `usage`, 4 of the input tokens cached and (vLLM)
        5 of the output tokens reasoning."""
        prompt, completion = self.usage["prompt_tokens"], self.usage["completion_tokens"]
        tools = [t for t in body.get("tools") or [] if t.get("type") == "function"]
        if tools:
            item = {"arguments": json.dumps({"city": "Taipei"}), "call_id": "call_1", "name": tools[0].get("name"),
                    "type": "function_call", "id": "fc_1", "status": "completed"}
        else:
            text = "".join(f"t{i} " for i in range(self.chunks))
            item = {"id": "msg_1", "content": [{"annotations": [], "text": text, "type": "output_text",
                                                "logprobs": None if self.responses == "vllm" else []}],
                    "role": "assistant", "status": "completed", "type": "message"}
        if self.responses == "llama":
            return {"completed_at": 1, "created_at": 1, "id": "chatcmpl-1", "model": body.get("model"),
                    "object": "response", "output": [item], "status": status,
                    "usage": {"input_tokens": prompt, "output_tokens": completion, "total_tokens": prompt + completion,
                              "input_tokens_details": {"cached_tokens": 4}}}
        usage = {"input_tokens": prompt, "input_tokens_details": {
                     "cached_tokens": 4, "cache_write_tokens": 0, "input_tokens_per_turn": [prompt],
                     "cached_tokens_per_turn": [4]},
                 "output_tokens": completion, "output_tokens_details": {
                     "reasoning_tokens": 5, "tool_output_tokens": 0, "output_tokens_per_turn": [completion],
                     "tool_output_tokens_per_turn": [0]},
                 "total_tokens": prompt + completion}
        return {"id": "resp_1", "created_at": 1, "incomplete_details": None, "instructions": body.get("instructions"),
                "metadata": None, "model": body.get("model"), "object": "response", "output": [item],
                "parallel_tool_calls": True, "temperature": 1.0, "tool_choice": body.get("tool_choice", "auto"),
                "tools": body.get("tools") or [], "top_p": 1.0, "background": False,
                "max_output_tokens": body.get("max_output_tokens") or 4000, "max_tool_calls": None,
                "previous_response_id": None, "prompt": None, "reasoning": None, "service_tier": "auto",
                "status": status, "text": None, "top_logprobs": None, "truncation": "disabled", "usage": usage,
                "user": None, "presence_penalty": 0.0, "frequency_penalty": 0.0, "kv_transfer_params": None,
                "ec_transfer_params": None, "input_messages": None, "output_messages": None}

    def blocks(self, body: dict) -> list[dict]:
        """A Messages answer's content: a tool_use block for the first tool when the request has tools, else text."""
        tools = body.get("tools") or []
        if tools:
            return [{"type": "tool_use", "id": "call-1", "name": tools[0].get("name"), "input": {"city": "Taipei"}}]
        return [{"type": "text", "text": f"hello from {self.name}"}]

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def posts(self, path: Optional[str] = None) -> list[dict]:
        return [s for s in self.seen if path is None or s["path"] == path]


def free_port() -> int:
    """A port nothing listens on (bound, then closed)."""
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_ready(workload_name: str, targets: list[tuple[int, int, Optional[str]]]) -> list[str]:
    """Replicas 0..n-1 of a deployment: on machine `node_id`, healthy, answering on 127.0.0.1:port,
    with the internal key `secret`. Returns their uids."""
    db = new_session()
    try:
        w = db.scalar(select(Workload).where(Workload.name == workload_name))
        reps = sorted(w.replicas, key=lambda r: r.ordinal)
        assert len(reps) == len(targets), (len(reps), len(targets))
        for r, (node_id, port, secret) in zip(reps, targets):
            r.node_id = node_id
            r.state = "healthy"
            r.reason = None
            r.final = False
            r.ports = [{"name": "http", "port": 8080, "host_port": port, "address": "127.0.0.1"}]
            r.secret = secret
        db.commit()
        return [r.uid for r in reps]
    finally:
        db.close()


def set_state(workload_name: str, ordinal: int, state: str, reason: Optional[str] = None) -> None:
    db = new_session()
    try:
        r = db.scalar(select(Replica).join(Workload).where(Workload.name == workload_name, Replica.ordinal == ordinal))
        r.state, r.reason = state, reason
        db.commit()
    finally:
        db.close()


def new_key(c: TestClient, name: str = "laptop", status: int = 201, **body) -> dict:
    r = c.post("/api/keys", json={"name": name, **body})
    assert r.status_code == status, r.text
    return r.json()


def api_client(app_client: TestClient, key: Optional[str] = None) -> TestClient:
    """A program calling /v1: no cookies, no console headers."""
    c = TestClient(app_client.app, base_url="http://localhost")
    # The same event loop as the signed-in client (without running the app's startup again).
    c.portal = getattr(app_client, "portal", None)
    if key:
        c.headers["Authorization"] = f"Bearer {key}"
    return c


def reset_gateway() -> None:
    balancer.reset()
    key_limiter.reset()
    recorder.reset()


class LiveServer:
    """The app on a real uvicorn server in a thread (port chosen by the OS)."""

    def __init__(self):
        import uvicorn

        from forgeyard.app import create_app

        self.config = uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning", lifespan="on")
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.05)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.should_exit = True
        self.thread.join(timeout=20)
