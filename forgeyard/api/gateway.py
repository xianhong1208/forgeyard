"""The OpenAI-compatible gateway at /v1, for programs (the official OpenAI SDKs, curl, …).

Only API keys (`Authorization: Bearer fyk_…`) are accepted here, never the console's cookie, so a
web page cannot use a signed-in browser against it; for the same reason the console's CSRF rule
does not apply (clients are not browsers). The host check (421) does. No CORS headers are sent.

The console's playground (`/api/playground/…`) goes through the same code with the signed-in
user, under the console's own rules (cookie + CSRF), counted as "console" in usage. Its Classify view
(1.4.4) posts to `/api/playground/classify`. Its Vision tab
reaches vision models (1.4) at `/api/playground/vision/detect|segment|depth|classify` like any /v1 request
(forgeyard/gateway/vision.py). Its route to the exposed vision apps of 1.3 (`/api/playground/vision/<name>/<task>`)
answers 410 since 1.5.3 (#89, forgeyard/removed.py).

Videos (1.3, /v1/videos) are jobs (forgeyard/gateway/videojobs.py): POST answers at once, GET polls,
GET …/content fetches the MP4, DELETE cancels or deletes. The Playground's `/api/playground/videos…`
are the same, for the signed-in person's own jobs.

Anthropic's Messages API (1.6.7, #378, /v1/messages and /v1/messages/count_tokens; forgeyard/gateway/messages.py) also
takes the key as `x-api-key`, on those paths only, and answers errors in Anthropic's shape. The Playground does not
offer it, nor OpenAI's Responses API (1.6.7, /v1/responses, stateless; forgeyard/gateway/responses.py).

Files (1.6.6, #192, /v1/files) are the Batch API's input files (forgeyard/gateway/batchfiles.py): uploaded, listed,
read and deleted by the API key that made them. API keys only: the Playground has no files. Batches (/v1/batches:
create, retrieve, list, cancel; forgeyard/gateway/batches.py) run a file's lines on spare local slots; they too belong to
the key that made them.
"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from forgeyard import removed
from forgeyard.db import new_session
from forgeyard.gateway import (batches, batchfiles, classify, embeddings as gembeddings, imageedit, imagegen, keys, media as gmedia,
                               messages as gmessages, proxy, requestlog, responses as gresponses, speech, videogen,
                               videojobs, vision)
from forgeyard.gateway.balancer import balancer
from forgeyard.gateway.errors import GatewayError
from forgeyard.gateway.keys import KeyCaller
from forgeyard.security import mfa_policy, sessions

router = APIRouter(prefix="/v1", tags=["gateway"])
console = APIRouter(prefix="/api/playground", tags=["playground"])


def _authenticate(authorization: Optional[str]) -> KeyCaller:
    db = new_session()
    try:
        caller = keys.authenticate(db, authorization)
        db.commit()  # last_used_at
        requestlog.caller_known(caller)  # 1.6.3 (#40): an error answer from here on is this key's row
        return caller
    finally:
        db.close()


def _console_caller(token: Optional[str]) -> tuple[Optional[KeyCaller], Optional[str]]:
    db = new_session()
    try:
        row, reason = sessions.resolve(db, token)
        if row is None:
            return None, reason
        if mfa_policy.due(db, row.user):  # 1.6.0 (#39): the setup of a required authenticator is overdue
            return None, mfa_policy.DUE_CODE
        caller = KeyCaller(source="console", user_id=row.user.id, username=row.user.username,
                           cloud=keys.console_cloud(db, row.user), user_budget_micros=row.user.budget_micros)
        requestlog.caller_known(caller)
        return caller, None
    finally:
        db.close()


def _route(name: str) -> Optional[proxy.Route]:
    db = new_session()
    try:
        return proxy.load_route(db, name)
    finally:
        db.close()


def _models() -> list[tuple[proxy.Route, int]]:
    db = new_session()
    try:
        return proxy.model_names(db)
    finally:
        db.close()


async def handle(request: Request, endpoint: str, caller: KeyCaller) -> JSONResponse:
    started = time.monotonic()
    route = None
    parsed = None
    try:
        kind = proxy.ENDPOINTS[endpoint][1]
        body = await proxy.read_body(request, await run_in_threadpool(proxy.body_ceiling))
        parsed = proxy.parse_body(body, request.headers.get("content-type", ""), kind)
        if kind == "vision":
            parsed.vision = endpoint.split("/", 1)[1]   # 1.4: detect, segment or depth; 1.4.4: classify
        route = await run_in_threadpool(_route, parsed.model)
        route = proxy.check_access(caller, route, parsed.model, endpoint)
        gmessages.local_only(route, endpoint)   # 1.6.7: /v1/messages to a model only providers serve
        gresponses.local_only(route, endpoint)  # 1.6.7: /v1/responses to a model only other providers serve
        if endpoint == speech.ENDPOINT:
            route = proxy.fit_speech(route, parsed)  # 1.3: checked, voice cloning refused, counted
        elif endpoint == imagegen.ENDPOINT:
            route = proxy.fit_images(route, parsed)  # 1.3: checked against each deployment's caps
        elif endpoint == imageedit.ENDPOINT:
            # 1.5.5: what the model does first (a model that edits none: edits_not_supported, images or not), then
            # how many images, then their URLs fetched by the gateway (only for a key that may use a model that edits),
            # every input's bytes, type and header size checked, then the deployments that edit and take them.
            imageedit.offered(route)
            imageedit.count(parsed.edit)
            await imageedit.fetch_all(parsed.edit)
            imageedit.check(parsed.edit)
            parsed.size = max(parsed.size, parsed.edit.bytes)
            route = proxy.fit_edits(route, parsed)
        elif endpoint == classify.ENDPOINT:
            # 1.4.4: checked, only the known fields sent on; 1.5.4: zero-shot labels to zero-shot deployments only
            route = proxy.fit_classify(route, parsed)
        elif endpoint == gembeddings.ENDPOINT:
            route = proxy.fit_embeddings(route, parsed)  # 1.5.4: typed items, images to models that embed them
        elif endpoint == gresponses.ENDPOINT:
            gresponses.check(parsed)   # 1.6.7: stateless, function tools only, store off, max_output_tokens
        # Images, audio and video (1.3): parts rebuilt, the route narrowed to what can take them,
        # media URLs fetched by the gateway, and the size checked again with them inlined.
        media = proxy.scan_media(parsed, endpoint)
        route = proxy.fit_route(route, parsed, parsed.size)
        route = proxy.fit_tools(route, parsed, endpoint)  # 1.6.7: `tools` only to deployments that call tools
        if media is not None and media.fetch:
            await gmedia.fetch_all(media)
            parsed.size = proxy.body_size(parsed)
            route = proxy.fit_route(route, parsed, parsed.size)
        if parsed.embed is not None and parsed.embed.fetch:
            # 1.5.4: image URLs to embed, fetched by the gateway through the same media rules, then inlined.
            await gembeddings.fetch_all(parsed.obj, parsed.embed)
            parsed.size = proxy.body_size(parsed)
            route = proxy.fit_route(route, parsed, parsed.size)
    except GatewayError as e:
        if parsed is not None:  # a body without a model is not counted under any model
            proxy.record(caller, parsed.model, route.deployment_id if route else None, e.status, started,
                         endpoint=endpoint, known=route is not None, error_code=e.code, stream=proxy.streams(parsed))
        return e.response()
    try:
        return await proxy.forward(request, caller=caller, route=route, endpoint=endpoint, parsed=parsed, started=started)
    except GatewayError as e:
        return e.response()


async def _api(request: Request, endpoint: str):
    try:
        caller = await run_in_threadpool(_authenticate, request.headers.get("authorization"))
    except GatewayError as e:
        return e.response()
    return await handle(request, endpoint, caller)


async def _anthropic(request: Request, endpoint: str):
    """/v1/messages*: the key from `Authorization` or `x-api-key`; every error answer in Anthropic's shape."""
    try:
        caller = await run_in_threadpool(_authenticate, gmessages.authorization(request.headers))
    except GatewayError as e:
        if e.code == "missing_api_key":
            e.message = gmessages.MISSING_KEY
        return gmessages.shaped(e.response())
    return gmessages.shaped(await handle(request, endpoint, caller))


@router.post("/messages")
async def messages_create(request: Request):
    """Anthropic's Messages API (1.6.7): a chat model's local replicas answer it themselves."""
    return await _anthropic(request, "messages")


@router.post("/messages/count_tokens")
async def messages_count_tokens(request: Request):
    return await _anthropic(request, "messages/count_tokens")


@router.api_route("/messages/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def messages_other(rest: str):
    """Anthropic's other Messages paths (Message Batches): not offered."""
    return gmessages.shaped(GatewayError(404, "unknown_endpoint", f"Forgeyard's gateway has no /v1/messages/{rest}. It "
                                                                  "serves POST /v1/messages and "
                                                                  "/v1/messages/count_tokens; Message Batches are not "
                                                                  "offered.").response())


@router.post("/responses")
async def responses_create(request: Request):
    """OpenAI's Responses API (1.6.7): a chat model's local replicas answer it themselves; nothing is stored."""
    return await _api(request, "responses")


@router.api_route("/responses/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def responses_other(rest: str, request: Request):
    """A stored response's paths (retrieve, delete, cancel, input items): 404, as Forgeyard stores none."""
    return gresponses.elsewhere(request.method, rest).response()


@router.post("/chat/completions")
async def chat_completions(request: Request):
    return await _api(request, "chat/completions")


@router.post("/completions")
async def completions(request: Request):
    return await _api(request, "completions")


@router.post("/embeddings")
async def embeddings(request: Request):
    return await _api(request, "embeddings")


@router.post("/rerank")
async def rerank(request: Request):
    return await _api(request, "rerank")


@router.post("/score")
async def score(request: Request):
    return await _api(request, "score")


@router.post("/audio/transcriptions")
async def transcriptions(request: Request):
    return await _api(request, "audio/transcriptions")


@router.post("/audio/translations")
async def translations(request: Request):
    return await _api(request, "audio/translations")


@router.post("/audio/speech")
async def speech_create(request: Request):
    return await _api(request, "audio/speech")


@router.post("/images/generations")
async def images_generate(request: Request):
    return await _api(request, "images/generations")


@router.post("/vision/detect")
async def vision_detect(request: Request):
    """Object detection (1.4): an image to a detection model; boxes, labels and scores back."""
    return await _api(request, "vision/detect")


@router.post("/vision/segment")
async def vision_segment(request: Request):
    """Segmentation (1.4): an image and a point or a box to a SAM 2 model; masks as PNGs back."""
    return await _api(request, "vision/segment")


@router.post("/vision/depth")
async def vision_depth(request: Request):
    """Depth estimation (1.4): an image to a depth model; a 16-bit depth PNG back."""
    return await _api(request, "vision/depth")


@router.post("/vision/classify")
async def vision_classify(request: Request):
    """Image classification (1.4.4, #141): an image to a classifier (fixed classes, or CLIP-like and told the labels);
    the best labels and their scores back."""
    return await _api(request, "vision/classify")
@router.post("/classify")
async def classify_text(request: Request):
    """Text classification (1.4.4): texts to a text classification model; each one's label and probabilities back."""
    return await _api(request, "classify")


@router.post("/images/edits")
async def images_edit(request: Request):
    """Image edits (1.5.5, #143): the prompt and the images to edit (multipart files or JSON image_url) to a model that
    edits (forgeyard/gateway/imageedit.py); base64 images back."""
    return await _api(request, "images/edits")


@router.post("/images/variations")
async def images_variations(request: Request):
    """Variations: closed, as at OpenAI (DALL-E 2's endpoint no longer takes requests). An edit with `n` and a prompt
    such as "a variation of this image" does the same."""
    try:
        await run_in_threadpool(_authenticate, request.headers.get("authorization"))
    except GatewayError as e:
        return e.response()
    return GatewayError(404, "endpoint_not_supported", "Forgeyard's gateway makes no variations (OpenAI's endpoint "
                                                       "no longer takes requests either). Send the image to "
                                                       "/v1/images/edits with n and a prompt such as \"a variation of "
                                                       "this image\".").response()


# ------------------------------------------------------------------ videos (1.3)
async def _caller(request: Request) -> KeyCaller:
    return await run_in_threadpool(_authenticate, request.headers.get("authorization"))


@router.post("/videos")
async def videos_create(request: Request):
    """A video job (OpenAI's Videos API): JSON or multipart (prompt, model, seconds, size)."""
    try:
        caller = await _caller(request)
    except GatewayError as e:
        return e.response()
    return await videojobs.submit(request, caller)


@router.get("/videos")
async def videos_list(request: Request, limit: Optional[str] = None, after: Optional[str] = None,
                      order: Optional[str] = None):
    try:
        return await videojobs.listing(await _caller(request), limit, after, order)
    except GatewayError as e:
        return e.response()


@router.get("/videos/{video_id}")
async def videos_get(video_id: str, request: Request):
    try:
        return await videojobs.retrieve(video_id, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.get("/videos/{video_id}/content")
async def videos_content(video_id: str, request: Request):
    try:
        return await videojobs.content(video_id, await _caller(request), request)
    except GatewayError as e:
        return e.response()


@router.delete("/videos/{video_id}")
async def videos_delete(video_id: str, request: Request):
    try:
        return await videojobs.remove(video_id, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.post("/videos/{video_id}/remix")
@router.post("/videos/sync")
async def videos_other(request: Request, video_id: str = ""):
    """Remixing a video (OpenAI's) and vLLM-Omni's synchronous videos: not offered."""
    try:
        await _caller(request)
    except GatewayError as e:
        return e.response()
    return GatewayError(404, "endpoint_not_supported", "Forgeyard's gateway makes videos as jobs only: POST /v1/videos, "
                                                       "then poll GET /v1/videos/{id}. Remixing is not offered.").response()


# ------------------------------------------------------------------ files (1.6.6, #192)
@router.post("/files")
async def files_upload(request: Request):
    """A batch input file (OpenAI's Files API): multipart with `file` and `purpose=batch`."""
    try:
        return await batchfiles.upload(request, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.get("/files")
async def files_list(request: Request, purpose: Optional[str] = None, limit: Optional[str] = None,
                     after: Optional[str] = None, order: Optional[str] = None):
    try:
        return await batchfiles.listing(await _caller(request), purpose, limit, after, order)
    except GatewayError as e:
        return e.response()


@router.get("/files/{file_id}")
async def files_get(file_id: str, request: Request):
    try:
        return await batchfiles.retrieve(file_id, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.get("/files/{file_id}/content")
async def files_content(file_id: str, request: Request):
    try:
        return await batchfiles.content(file_id, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.delete("/files/{file_id}")
async def files_delete(file_id: str, request: Request):
    try:
        return await batchfiles.remove(file_id, await _caller(request))
    except GatewayError as e:
        return e.response()


# ------------------------------------------------------------------ batches (1.6.6, #192)
@router.post("/batches")
async def batches_create(request: Request):
    """A batch (OpenAI's Batch API): input_file_id, endpoint, completion_window, optional metadata."""
    try:
        return await batches.create(request, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.get("/batches")
async def batches_list(request: Request, limit: Optional[str] = None, after: Optional[str] = None):
    try:
        return await batches.listing(await _caller(request), limit, after)
    except GatewayError as e:
        return e.response()


@router.get("/batches/{batch_id}")
async def batches_get(batch_id: str, request: Request):
    try:
        return await batches.retrieve(batch_id, await _caller(request))
    except GatewayError as e:
        return e.response()


@router.post("/batches/{batch_id}/cancel")
async def batches_cancel(batch_id: str, request: Request):
    try:
        return await batches.cancel(batch_id, await _caller(request))
    except GatewayError as e:
        return e.response()


def _speaks_out(sp: Optional[speech.Speaks]) -> dict:
    """What a client can ask of the deployment besides the voice."""
    if sp is None:
        return {}
    return {"formats": list(sp.formats), "default_format": sp.default_format, "stream_formats": list(sp.stream_formats),
            "max_input_chars": sp.max_chars}


async def voices(model: Optional[str], caller: KeyCaller):
    """A speech model's voices (1.3), asked of one of its ready replicas (kept a few minutes):
    {"object": "list", "model", "voices": [{"id", "name", "language"?, "gender"?}], "default", and what it
    makes: "formats", "default_format", "stream_formats", "max_input_chars"}."""
    if not model:
        raise GatewayError(400, "invalid_request", "Say which model: GET /v1/audio/voices?model=<model>.", param="model")
    route = await run_in_threadpool(_route, model)
    route = proxy.check_access(caller, route, model, speech.ENDPOINT)
    groups = [g for tier in route.tiers for g in tier.locals]
    ready = [(g, t) for g in groups for t in g.replicas]
    if not ready:
        known = next((g.speaks.model_voices for g in groups if g.speaks and g.speaks.model_voices), ())
        if known:
            sp = next(g.speaks for g in groups if g.speaks)
            default = sp.default_voice if sp.default_voice in known else known[0]
            return {"object": "list", "model": model, "voices": [{"id": v, "name": v} for v in known], "default": default,
                    **_speaks_out(sp)}
        reason = "; ".join(g.reason for g in groups if g.reason)
        raise GatewayError(503, "no_ready_replica", f"{model!r} has no ready replica. {reason}".strip())
    t = balancer.order(f"{route.served_name}#voices", [t for _, t in ready])[0]
    g = next(gr for gr, tr in ready if tr.uid == t.uid)
    found = await speech.voices_for(g.deployment_id, g.speaks, proxy.client(), t.url, t.secret, extensions=t.ext)
    if found is None:
        raise GatewayError(502, "upstream_error", f"{model!r} did not list its voices.")
    ids = [v["id"] for v in found]
    default = g.speaks.default_voice if g.speaks and g.speaks.default_voice in ids else (ids[0] if ids else None)
    return {"object": "list", "model": model, "voices": found, "default": default, **_speaks_out(g.speaks)}


@router.get("/audio/voices")
async def list_voices(request: Request, model: Optional[str] = None):
    try:
        caller = await run_in_threadpool(_authenticate, request.headers.get("authorization"))
        return await voices(model, caller)
    except GatewayError as e:
        return e.response()


@router.post("/audio/voices")
@router.delete("/audio/voices/{name:path}")
async def upload_voice(request: Request, name: str = ""):
    """Uploading or deleting a voice (vLLM-Omni's voice cloning): not in 1.3."""
    try:
        await run_in_threadpool(_authenticate, request.headers.get("authorization"))
    except GatewayError as e:
        return e.response()
    return GatewayError(400, "voice_cloning_not_supported", "Voice cloning is not available: voices cannot be "
                                                            "uploaded. GET /v1/audio/voices?model=<model> lists the "
                                                            "model's own voices.").response()


def _model_out(name: str, created: int) -> dict:
    return {"id": name, "object": "model", "created": created, "owned_by": "forgeyard"}


@router.get("/models")
async def list_models(request: Request):
    """The models this key may use (every route, or the key's allowlist; cloud-only models only with
    the key's cloud setting on; not a model whose deployments were all stopped)."""
    try:
        caller = await run_in_threadpool(_authenticate, request.headers.get("authorization"))
    except GatewayError as e:
        return e.response()
    rows = await run_in_threadpool(_models)
    data = [_model_out(r.served_name, c) for r, c in rows
            if proxy.visible(caller.cloud, r.has_local) and proxy.serving(r, caller.cloud)
            and (caller.models is None or r.served_name in caller.models)]
    return {"object": "list", "data": data}


@router.get("/models/{model:path}")
async def get_model(model: str, request: Request):
    try:
        caller = await run_in_threadpool(_authenticate, request.headers.get("authorization"))
    except GatewayError as e:
        return e.response()
    rows = {r.served_name: (r, c) for r, c in await run_in_threadpool(_models) if proxy.visible(caller.cloud, r.has_local)}
    if model not in rows:
        return GatewayError(404, "model_not_found", f"The model {model!r} does not exist.", param="model").response()
    if caller.models is not None and model not in caller.models:
        return GatewayError(403, "model_not_allowed", f"This API key may not use the model {model!r}.",
                            param="model").response()
    route, created = rows[model]
    if not proxy.serving(route, caller.cloud):
        return GatewayError(404, "model_not_found", f"The model {model!r} is stopped. Start its deployment to use it.",
                            param="model").response()
    return _model_out(model, created)


@router.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def unknown(rest: str):
    return GatewayError(404, "unknown_endpoint", f"Forgeyard's gateway has no /v1/{rest}. It serves /v1/models, "
                                                 "/v1/chat/completions, /v1/completions, /v1/embeddings, /v1/rerank, "
                                                 "/v1/messages, /v1/messages/count_tokens, /v1/responses, "
                                                 "/v1/score, /v1/audio/transcriptions, /v1/audio/speech, "
                                                 "/v1/audio/voices, /v1/images/generations, /v1/images/edits, "
                                                 "/v1/videos, /v1/files, /v1/batches and "
                                                 "/v1/vision/detect, /segment, /depth and /classify, and "
                                                 "/v1/classify.").response()


# ------------------------------------------------------------------ the console's playground
def image_options(model: Optional[str], caller: KeyCaller) -> dict:
    """What an image model's deployments take (1.3), for the Playground's Image tab: the most images per
    request, the largest side, the default size, the multiple sizes must be of, the formats, the most
    steps, the longest prompt, and (1.5.5) what it does with images given to it (over every deployment of the
    route: what at least one takes)."""
    if not model:
        raise GatewayError(400, "invalid_request", "Say which model: ?model=<model>.", param="model")
    route = proxy.check_access(caller, _route(model), model, imagegen.ENDPOINT)
    ds = [g.draws for tier in route.tiers for g in tier.locals if g.draws is not None]
    if not ds:
        raise GatewayError(503, "no_target", f"{model!r} has no image deployment.")
    first = ds[0]
    eds = [d for d in ds if d.edit > 0]
    return {"model": model, "max_n": max(d.max_n for d in ds), "max_side": max(d.max_side for d in ds),
            "default_size": f"{first.width}x{first.height}", "multiple": min(d.multiple for d in ds),
            "formats": sorted({f for d in ds for f in d.formats}, key=imagegen.FORMATS.index),
            "max_steps": max(d.max_steps for d in ds), "max_prompt_chars": max(d.max_prompt for d in ds),
            # 1.5.5 (#143): whether it makes images from text, and its edits: the most input images a request may
            # give (0: it edits nothing), the largest of them, the formats an edit comes back in.
            "generate": any(d.generate for d in ds), "edit": max((d.edit for d in eds), default=0),
            "max_input_side": max((d.max_input_side for d in eds), default=0),
            "edit_formats": sorted({f for d in eds for f in d.edit_formats}, key=imagegen.FORMATS.index)}


@console.get("/images/options")
async def playground_image_options(request: Request, model: Optional[str] = None):
    caller, reason = await run_in_threadpool(_console_caller, request.cookies.get(sessions.COOKIE))
    if caller is None:
        return _not_signed_in(reason)
    try:
        return await run_in_threadpool(image_options, model, caller)
    except GatewayError as e:
        return e.response()


def video_options(model: Optional[str], caller: KeyCaller) -> dict:
    """What a video model's deployments take (1.3), for the Playground's Video panel: sizes (the default, the
    largest side, the multiple), lengths (the default, the longest), frames per second, the longest prompt,
    how long results are kept (over every deployment of the route: what at least one takes), and the start image
    (1.5.5)."""
    if not model:
        raise GatewayError(400, "invalid_request", "Say which model: ?model=<model>.", param="model")
    route = proxy.check_access(caller, _route(model), model, videogen.ENDPOINT)
    fs = [g.films for tier in route.tiers for g in tier.locals if g.films is not None]
    if not fs:
        raise GatewayError(503, "no_target", f"{model!r} has no video deployment.")
    first = fs[0]
    return {"model": model, "default_size": f"{first.width}x{first.height}", "max_side": max(f.max_side for f in fs),
            "max_pixels": max(f.max_pixels for f in fs), "multiple": min(f.multiple for f in fs),
            "seconds": first.seconds, "max_seconds": max(f.max_seconds for f in fs), "fps": first.fps,
            "max_steps": max(f.max_steps for f in fs), "max_prompt_chars": max(f.max_prompt for f in fs),
            "keep_minutes": max(f.keep for f in fs) // 60,
            **dict(zip(("image_input", "max_input_side"), videogen.start_image(fs)))}   # 1.5.5 (#143)


async def _console(request: Request):
    caller, reason = await run_in_threadpool(_console_caller, request.cookies.get(sessions.COOKIE))
    return caller, (None if caller is not None else _not_signed_in(reason))


@console.get("/videos/options")
async def playground_video_options(request: Request, model: Optional[str] = None):
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    try:
        return await run_in_threadpool(video_options, model, caller)
    except GatewayError as e:
        return e.response()


@console.post("/videos")
async def playground_videos_create(request: Request):
    """A video job as the signed-in person (1.3): the /v1/videos rules, counted as "console"."""
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    return await videojobs.submit(request, caller)


@console.get("/videos")
async def playground_videos_list(request: Request, limit: Optional[str] = None, after: Optional[str] = None,
                                 order: Optional[str] = None):
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    try:
        return await videojobs.listing(caller, limit, after, order)
    except GatewayError as e:
        return e.response()


@console.get("/videos/{video_id}")
async def playground_videos_get(video_id: str, request: Request):
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    try:
        return await videojobs.retrieve(video_id, caller)
    except GatewayError as e:
        return e.response()


@console.get("/videos/{video_id}/content")
async def playground_videos_content(video_id: str, request: Request):
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    try:
        return await videojobs.content(video_id, caller, request)
    except GatewayError as e:
        return e.response()


@console.delete("/videos/{video_id}")
async def playground_videos_delete(video_id: str, request: Request):
    caller, denied = await _console(request)
    if denied is not None:
        return denied
    try:
        return await videojobs.remove(video_id, caller)
    except GatewayError as e:
        return e.response()


@console.get("/audio/voices")
async def playground_voices(request: Request, model: Optional[str] = None):
    """The playground's voice list for a speech model, as the signed-in user."""
    caller, reason = await run_in_threadpool(_console_caller, request.cookies.get(sessions.COOKIE))
    if caller is None:
        return _not_signed_in(reason)
    try:
        return await voices(model, caller)
    except GatewayError as e:
        return e.response()


def _not_signed_in(reason: Optional[str]) -> JSONResponse:
    if reason == mfa_policy.DUE_CODE:
        return JSONResponse({"detail": {"code": reason, "message": "Add an authenticator app in My account first: "
                                        "two-factor sign-in is required for your account."}}, status_code=403)
    return JSONResponse({"detail": {"code": "not_signed_in" if reason == "no_session" else "session_ended",
                                    "message": "Sign in to continue.", "reason": reason}}, status_code=401)


def _vision_options() -> dict:
    db = new_session()
    try:
        return vision.options(db)
    finally:
        db.close()


@console.get("/vision/options")
async def playground_vision_options(request: Request):
    """The vision models (1.4), for the Playground's Vision tab."""
    caller, reason = await run_in_threadpool(_console_caller, request.cookies.get(sessions.COOKIE))
    if caller is None:
        return _not_signed_in(reason)
    return await run_in_threadpool(_vision_options)


@console.post("/vision/{workload}/{task}", include_in_schema=False)
async def playground_vision(workload: str, task: str):
    """Removed in 1.5.3 (#89): the exposed vision apps of 1.3. 410."""
    return removed.gone("vision-apps")


@console.post("/{endpoint:path}")
async def playground(endpoint: str, request: Request):
    """The playground's requests: the same routing as /v1, as the signed-in user, without an API
    key (none is created or shown). Errors keep the gateway's shape; 401 sends the UI to sign-in."""
    if endpoint not in proxy.ENDPOINTS or endpoint in gmessages.ENDPOINTS or endpoint == gresponses.ENDPOINT:
        return JSONResponse({"detail": {"code": "not_found", "message": "No such playground endpoint."}}, status_code=404)
    caller, reason = await run_in_threadpool(_console_caller, request.cookies.get(sessions.COOKIE))
    if caller is None:
        return _not_signed_in(reason)
    return await handle(request, endpoint, caller)
