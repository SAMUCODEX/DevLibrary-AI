"""DevLibrary's same-origin loopback API and public frontend."""
import asyncio
from collections import deque
from contextlib import aclosing, asynccontextmanager
import json
import re
from pathlib import Path
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, Request
import httpx
from pydantic import ValidationError
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.responses import FileResponse, JSONResponse, StreamingResponse

from .chat import ChatRequest
from .lab import LabRequest, Laboratory
from .config import Settings
from .ollama import Ollama, ProviderError
from .policy import (
    AUTHORIZED_PROVIDERS, DEFAULT_MODEL_ID, EXPERIMENTAL, MODELS, OLLAMA,
    PROFILE_MODEL, ZERO_COST,
)
from .remote_hub import RemoteHub
from .retrieval import Retriever
from .router import infer, prepare

ROOT = Path(__file__).resolve().parents[2]
LOOPBACK = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?\Z", re.IGNORECASE)
BODY_LIMIT = 65536
ASSET_FOLDERS = {"js": ".js", "css": ".css", "assets/icons": ".svg"}
HTTP_ERROR = {"busy": 429, "quota": 429, "resident_model": 409, "policy": 403, "unavailable": 503, "timeout": 504}


def error_response(code, message, status, **fields):
    return JSONResponse({"error": {"code": code, "message": message}, **fields}, status_code=status)


class BrowserBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        host = hosts[0].lower() if len(hosts) == 1 else ""
        api = scope["path"].startswith("/api/")

        async def protected_send(event):
            if event["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=event)
                response_headers["X-Content-Type-Options"] = "nosniff"
                response_headers["Referrer-Policy"] = "no-referrer"
                response_headers["Cross-Origin-Resource-Policy"] = "same-origin"
                response_headers["Content-Security-Policy"] = (
                    "default-src 'self'; object-src 'none'; base-uri 'none'; "
                    "frame-ancestors 'none'; form-action 'self'"
                )
                if api:
                    response_headers["Cache-Control"] = "no-store"
            await send(event)

        denial = None
        if not LOOPBACK.fullmatch(host):
            denial = error_response("invalid_host", "Se requiere un host local.", 400)
        elif api and (
            (origins and origins != [f"http://{host}"])
            or headers.get("sec-fetch-site") in {"cross-site", "same-site"}
        ):
            denial = error_response("invalid_origin", "Se requiere el mismo origen.", 403)
        if denial:
            await denial(scope, receive, protected_send)
            return
        await self.app(scope, receive, protected_send)


async def read_chat(request, schema=ChatRequest):
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json" or request.headers.get("content-encoding", "identity") != "identity":
        return error_response("content_type", "Envía JSON sin comprimir.", 415)
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > BODY_LIMIT:
                    return error_response("too_large", "La solicitud supera el tamaño permitido.", 413)
                body.extend(chunk)
    except TimeoutError:
        return error_response("request_timeout", "Se agotó la recepción de la solicitud.", 408)
    except ClientDisconnect:
        return error_response("disconnected", "La consulta se desconectó.", 400)
    try:
        return schema.model_validate_json(bytes(body))
    except ValidationError:
        return error_response("invalid_request", "Revisa el mensaje, el historial, el modo y el perfil.", 422)


async def until_disconnect(operation, receive):
    async def watch():
        while (await receive())["type"] != "http.disconnect":
            pass

    tasks = (asyncio.create_task(operation), asyncio.create_task(watch()))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tasks[0].done():
            return tasks[0].result()
        return None
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class ChatStream(StreamingResponse):
    send_timeout = 5

    async def __call__(self, scope, receive, send):
        async def bounded_send(message):
            async with asyncio.timeout(self.send_timeout):
                await send(message)

        async def respond():
            async with aclosing(self.body_iterator):
                await self.stream_response(bounded_send)

        try:
            await until_disconnect(respond(), receive)
        except (OSError, TimeoutError):
            # A closed or stalled client cannot keep the inference slot.
            return


def create_app(settings=None, *, transport=None, remote_transport=None, remote_root=ROOT):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(
            base_url=settings.ollama_url, trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(settings.request_timeout, connect=2, pool=2),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            transport=transport,
        ) as client:
            app.state.ollama = Ollama(client, settings)
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(45, connect=5, pool=3),
                limits=httpx.Limits(max_connections=3, max_keepalive_connections=3),
                transport=remote_transport,
            ) as upstream:
                app.state.remote = RemoteHub(upstream, remote_root)
                try:
                    yield
                finally:
                    app.state.remote.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.add_middleware(BrowserBoundary)
    library = Retriever(ROOT)
    lab = Laboratory(ROOT)
    recent = deque()

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "apiVersion": 1, "localOnly": app.state.remote.ready() is None, "defaultModelId": DEFAULT_MODEL_ID,
                "defaultProfile": "ECO", "costPolicy": ZERO_COST, "libraryVersion": library.catalog_version}

    async def model_catalog():
        try:
            async with asyncio.timeout(4):
                available = await app.state.ollama.available_models()
            reason = None
        except (ProviderError, TimeoutError):
            available = {}
            reason = "ollama_unavailable"
        return {
            "defaultModelId": DEFAULT_MODEL_ID,
            "defaultProfile": "ECO",
            "costPolicy": ZERO_COST,
            "authorizedProviders": AUTHORIZED_PROVIDERS,
            "models": [
                {"id": model_id, "provider": OLLAMA, "model": model, "local": True,
                 "available": model in available, "digest": available.get(model),
                 "zeroCostVerified": model in available,
                 "disabledReason": None if model in available else reason or "not_verified",
                 "experimental": model == EXPERIMENTAL, "manualOnly": model == EXPERIMENTAL,
                 "profiles": [name for name, candidate in PROFILE_MODEL.items() if candidate == model]}
                for model_id, model in MODELS.items()
            ] + app.state.remote.model_rows(),
        }

    @app.get("/api/models")
    async def models():
        return await model_catalog()

    @app.get("/api/quota")
    async def quota():
        return {"models": app.state.remote.model_rows()}

    @app.get("/api/lab")
    async def lab_catalog():
        return lab.catalog((await model_catalog())["models"])

    def admitted():
        now = monotonic()
        while recent and now - recent[0] >= 60:
            recent.popleft()
        if len(recent) >= settings.requests_per_minute:
            return False
        recent.append(now)
        return True

    async def deliver(request, events, request_id, *, stream=False, record=None):
        if stream:
            async def sse():
                async with aclosing(events) as source:
                    try:
                        async for event, payload in source:
                            yield encode_event(event, payload)
                    except ProviderError as error:
                        yield encode_event("error", provider_failure(error, request_id))

            return ChatStream(sse(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

        async def collect():
            parts = []
            meta = {}
            async with aclosing(events) as source:
                try:
                    async for event, payload in source:
                        if event == "meta":
                            meta = payload
                        elif event == "delta":
                            parts.append(payload["text"])
                        elif event == "done":
                            answer = payload["document"]["summary"] if "document" in payload else "".join(parts)
                            return JSONResponse({**meta, **payload, **(record or {}), "answer": answer})
                except ProviderError as error:
                    return JSONResponse(
                        {**meta, **provider_failure(error, request_id), **(record or {}), "answer": "".join(parts)},
                        status_code=HTTP_ERROR.get(error.code, 502),
                    )
            return error_response("incomplete_stream", "El proveedor interrumpió la respuesta.", 502)

        response = await until_disconnect(collect(), request.receive)
        return response or error_response("disconnected", "La consulta se desconectó.", 400)

    @app.post("/api/lab/run")
    async def lab_run(request: Request):
        parsed = await read_chat(request, LabRequest)
        if not isinstance(parsed, LabRequest):
            return parsed
        if not admitted():
            return error_response("rate_limit", "Límite de consultas por minuto alcanzado.", 429)
        try:
            selection, plan, record = lab.prepare(parsed)
        except ValueError:
            return error_response("invalid_request", "Revisa el caso, el candidato y el consentimiento.", 422)
        mocked = remote_transport is not None if plan.remote else transport is not None
        record["executionKind"] = "simulated" if mocked else "live"
        request_id = uuid4().hex
        return await deliver(request, infer(app.state.ollama, app.state.remote, selection, plan, request_id,
                                           allow_fallback=False), request_id, record=record)

    @app.post("/api/chat")
    @app.post("/api/chat/stream")
    async def chat(request: Request):
        parsed = await read_chat(request)
        if not isinstance(parsed, ChatRequest):
            return parsed

        if not admitted():
            return error_response("rate_limit", "Límite de consultas por minuto alcanzado.", 429)
        request_id = uuid4().hex
        card, excerpts = library.retrieve(parsed.message, include_covered=parsed.mode == "manual")
        if card and parsed.mode != "manual":
            async def events():
                yield "meta", {"provider": "library", "model": None, "profile": None,
                               "requestId": request_id, "mode": parsed.mode, "experimental": False}
                yield "done", {"status": "complete", "finishReason": "library", "truncated": False,
                               "metrics": None, "sources": card["sources"], "document": card}
            delivery = events()
        else:
            try:
                plan = prepare(parsed, settings, excerpts)
            except (ValueError, UnicodeError):
                return error_response("context_limit", "Acorta la consulta o elige BALANCED.", 422)
            delivery = infer(app.state.ollama, app.state.remote, parsed, plan, request_id)

        return await deliver(request, delivery, request_id, stream=request.url.path.endswith("/stream"))

    public = {name: ROOT / name for name in ("index.html", "biblioteca.html", "estados.html", "model-lab.html")}
    public[""] = public["index.html"]
    for folder, extension in ASSET_FOLDERS.items():
        for path in (ROOT / folder).glob(f"*{extension}"):
            if not path.name.startswith("."):
                public[path.relative_to(ROOT).as_posix()] = path

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    async def frontend(path: str):
        file = public.get(path)
        if file and file.resolve() == file and file.is_file():
            return FileResponse(file)
        return error_response("not_found", "Recurso no disponible.", 404)

    return app


def encode_event(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True, allow_nan=False)}\n\n"


def provider_failure(error, request_id):
    message = {"code": error.code, "message": error.message}
    retry_after = getattr(error, "retry_after", None)
    if isinstance(retry_after, (int, float)) and 0 < retry_after <= 604800:
        message["retryAfterSeconds"] = retry_after
    return {"error": message, "requestId": request_id, "status": "error", "metrics": error.metrics}


app = create_app()
