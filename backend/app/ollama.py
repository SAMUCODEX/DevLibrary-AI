"""Local Ollama transport, inference admission, and content-free metrics."""

import asyncio
import ipaddress
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from typing import Any

import httpx

from .config import Profile, Settings
from .policy import (
    EXPERIMENTAL, OLLAMA_DIGESTS, PROFILE_MODEL, approved_ollama_tags,
    is_ollama_remote, normalize_digest, ollama_name,
)

LOGGER = logging.getLogger("devlibrary.ollama")
MAX_FRAME_BYTES = 1024 * 1024
MAX_ANSWER_BYTES = 256 * 1024


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
        self.metrics: dict[str, Any] | None = None


def _digest(record: dict) -> str | None:
    return normalize_digest(record.get("digest"))


def _status(response: httpx.Response) -> None:
    if response.is_success:
        return
    if response.status_code in (429, 503):
        raise ProviderError("busy", "Ollama está ocupado. Intenta de nuevo en unos segundos.")
    if response.status_code in (401, 403):
        raise ProviderError("auth", "Ollama rechazó la solicitud local.")
    if response.status_code == 404:
        raise ProviderError("unavailable", "El recurso requerido no está disponible en Ollama.")
    raise ProviderError("upstream", "Ollama devolvió un error.")


def _object(raw: bytes) -> dict:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise ProviderError("invalid_response", "Ollama devolvió datos inválidos.") from None
    if not isinstance(value, dict):
        raise ProviderError("invalid_response", "Ollama devolvió datos inválidos.")
    return value


def _records(response: dict) -> list[dict]:
    records = response.get("models")
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise ProviderError("invalid_response", "Ollama devolvió un inventario inválido.")
    return records


def _count(record: dict, key: str) -> int | None:
    value = record.get(key)
    return value if type(value) is int and 0 <= value <= (2**63 - 1) else None


def _seconds(record: dict, key: str) -> float | None:
    value = _count(record, key)
    return value / 1_000_000_000 if value is not None else None


async def _ndjson(response: httpx.Response) -> AsyncIterator[dict]:
    pending = bytearray()
    async for chunk in response.aiter_bytes():
        lines = chunk.split(b"\n")
        for part in lines[:-1]:
            pending.extend(part)
            if len(pending) > MAX_FRAME_BYTES:
                raise ProviderError("invalid_response", "Ollama devolvió un fragmento demasiado grande.")
            if pending.strip():
                yield _object(pending)
            pending.clear()
        pending.extend(lines[-1])
        if len(pending) > MAX_FRAME_BYTES:
            raise ProviderError("invalid_response", "Ollama devolvió un fragmento demasiado grande.")
    if pending.strip():
        yield _object(pending)


class Ollama:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        endpoint = client.base_url
        try:
            local = ipaddress.ip_address(endpoint.host).is_loopback
        except ValueError:
            local = False
        if (not local or endpoint.scheme != "http" or endpoint.userinfo or
                endpoint.path != "/" or endpoint.query or endpoint.fragment):
            raise ValueError("Ollama requiere una URL HTTP con IP loopback.")
        self.client = client
        self.settings = settings
        self._lock = asyncio.Lock()
        self._waiting = 0
        self._managed: tuple[str, str] | None = None

    @asynccontextmanager
    async def _slot(self):
        if self._lock.locked() or self._waiting:
            if self._waiting >= self.settings.queue_size:
                raise ProviderError("busy", "La cola de inferencia local está llena.")
            self._waiting += 1
            try:
                async with asyncio.timeout(self.settings.queue_timeout):
                    await self._lock.acquire()
            except TimeoutError:
                raise ProviderError("busy", "Se agotó la espera para usar Ollama.") from None
            finally:
                self._waiting -= 1
        else:
            await self._lock.acquire()
        try:
            yield
        finally:
            self._lock.release()

    async def _json(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = await self.client.request(method, path, follow_redirects=False, **kwargs)
        except httpx.TimeoutException:
            raise ProviderError("timeout", "Ollama no respondió a tiempo.") from None
        except httpx.RequestError:
            raise ProviderError("unavailable", "No se pudo conectar a Ollama local.") from None
        _status(response)
        return _object(response.content)

    async def inventory(self) -> dict[str, str]:
        records = _records(await self._json("GET", "/api/tags"))
        return approved_ollama_tags(records)

    async def _show(self, model: str) -> dict:
        response = await self._json("POST", "/api/show", json={"model": model})
        capabilities = response.get("capabilities")
        if is_ollama_remote(response) or not isinstance(capabilities, list) or "completion" not in capabilities:
            raise ProviderError("policy", "El modelo no acredita inferencia local de chat.")
        return response

    async def available_models(self) -> dict[str, str]:
        """Return the installed allowlisted tags that also pass local chat verification."""
        available = {}
        try:
            async with asyncio.timeout(self.settings.request_timeout):
                for model, digest in (await self.inventory()).items():
                    try:
                        await self._show(model)
                    except ProviderError as error:
                        if error.code not in {"policy", "unavailable"}:
                            raise
                    else:
                        available[model] = digest
        except TimeoutError:
            raise ProviderError("timeout", "Ollama no respondió a tiempo.") from None
        return available

    async def _prepare_residency(self, model: str, inventory: dict[str, str], num_ctx: int) -> str:
        digest = inventory[model]
        residents = _records(await self._json("GET", "/api/ps"))
        others = [record for record in residents if ollama_name(record) != model]
        if others:
            if not self.settings.ollama_exclusive or len(residents) != 1 or self._managed is None:
                raise ProviderError("resident_model", "Otro modelo está en memoria de Ollama. Espera a que se libere antes de cambiar.")
            previous_model, previous_digest = self._managed
            if (ollama_name(others[0]) != previous_model or _digest(others[0]) != previous_digest or
                    inventory.get(previous_model) != previous_digest or is_ollama_remote(others[0])):
                raise ProviderError("resident_model", "Otro modelo está en memoria de Ollama. Espera a que se libere antes de cambiar.")
            await self._show(previous_model)
            await self._json("POST", "/api/generate", json={
                "model": previous_model, "keep_alive": 0, "stream": False,
            })
            for _ in range(4):
                residents = _records(await self._json("GET", "/api/ps"))
                if not residents:
                    break
                if len(residents) != 1 or ollama_name(residents[0]) != previous_model or _digest(residents[0]) != previous_digest:
                    break
                await asyncio.sleep(0.05)
            if residents:
                raise ProviderError("resident_model", "Ollama todavía tiene un modelo en memoria. Intenta de nuevo cuando se libere.")
            self._managed = None
        if not residents:
            if self.settings.ollama_exclusive:
                self._managed = (model, digest)
            return "cold"
        if len(residents) != 1 or _digest(residents[0]) != digest or is_ollama_remote(residents[0]):
            raise ProviderError("resident_model", "El modelo en memoria no coincide con el modelo local instalado.")
        resident_context = _count(residents[0], "context_length")
        return "warm" if resident_context in (None, num_ctx) else "unknown"

    async def _frames(self, body: dict) -> AsyncIterator[dict]:
        async with self.client.stream("POST", "/api/chat", json=body, follow_redirects=False) as response:
            _status(response)
            async for frame in _ndjson(response):
                yield frame

    async def stream(
        self, model: str, profile_name: str, profile: Profile, messages: list[dict[str, str]],
    ) -> AsyncIterator[tuple[str, dict]]:
        started = time.monotonic()
        experimental = model == EXPERIMENTAL
        metrics: dict[str, Any] = {
            "model": model if model in OLLAMA_DIGESTS else None,
            "profile": profile_name if profile_name in {"ECO", "BALANCED", "DEEP"} else None,
            "digest": None,
            "residency": "unknown",
            "totalSeconds": None,
            "ollamaTotalSeconds": None,
            "loadSeconds": None,
            "generationSeconds": None,
            "ttftSeconds": None,
            "inputTokens": None,
            "generatedTokens": None,
            "tokensPerSecond": None,
            "finishReason": None,
            "truncated": False,
            "status": "error",
            "error": None,
        }
        error_code = None
        visible_bytes = 0
        try:
            if model not in OLLAMA_DIGESTS or PROFILE_MODEL.get(profile_name) != model:
                raise ProviderError("policy", "La combinación de modelo y perfil no está permitida.")
            async with self._slot():
                deadline = asyncio.get_running_loop().time() + self.settings.request_timeout
                async with asyncio.timeout_at(deadline):
                    inventory = await self.inventory()
                    digest = inventory.get(model)
                    if digest is None:
                        raise ProviderError("unavailable", "El modelo local no está instalado o no coincide con la revisión autorizada.")
                    metrics["digest"] = digest
                    metadata = await self._show(model)
                    metrics["residency"] = await self._prepare_residency(model, inventory, profile.num_ctx)
                body = {
                    "model": model,
                    "messages": messages,
                    "stream": True,
                    "keep_alive": profile.keep_alive,
                    "options": {
                        "num_ctx": profile.num_ctx,
                        "num_predict": profile.num_predict,
                        "temperature": profile.temperature,
                    },
                }
                thinking = metadata.get("thinking")
                values = thinking.get("values") if isinstance(thinking, dict) else None
                legacy_thinking = thinking is None and "thinking" in metadata["capabilities"]
                if experimental and (legacy_thinking or isinstance(values, list) and any(value is False for value in values)):
                    body["think"] = False
                async with aclosing(self._frames(body)) as frames:
                    while True:
                        try:
                            async with asyncio.timeout_at(deadline):
                                frame = await anext(frames)
                        except StopAsyncIteration:
                            raise ProviderError("incomplete_stream", "Ollama cerró el flujo antes de terminar.") from None
                        if is_ollama_remote(frame):
                            raise ProviderError("policy", "Ollama indicó que la respuesta no es local.")
                        if frame.get("model", model) != model or "error" in frame:
                            raise ProviderError("upstream", "Ollama interrumpió la generación.")
                        if frame.get("done") is True:
                            self._finish(frame, metrics, experimental)
                        message = frame.get("message", {})
                        if not isinstance(message, dict):
                            raise ProviderError("invalid_response", "Ollama devolvió un fragmento inválido.")
                        content = message.get("content", "")
                        if not isinstance(content, str):
                            raise ProviderError("invalid_response", "Ollama devolvió un fragmento inválido.")
                        if content and not experimental:
                            try:
                                visible_bytes += len(content.encode("utf-8"))
                            except UnicodeEncodeError:
                                raise ProviderError("invalid_response", "Ollama devolvió un fragmento inválido.") from None
                            if visible_bytes > MAX_ANSWER_BYTES:
                                raise ProviderError("invalid_response", "Ollama excedió el límite de salida.")
                            if metrics["ttftSeconds"] is None and content.strip():
                                metrics["ttftSeconds"] = time.monotonic() - started
                            yield "delta", {"text": content}
                        if frame.get("done") is True:
                            if metrics["status"] == "complete" and metrics["ttftSeconds"] is None:
                                metrics["status"] = "unverified"
                            break
        except (asyncio.CancelledError, GeneratorExit):
            error_code, metrics["status"] = "cancelled", "cancelled"
            raise
        except ProviderError as error:
            error_code, metrics["status"], error.metrics = error.code, "error", metrics
            raise
        except (TimeoutError, httpx.TimeoutException):
            error_code, metrics["status"] = "timeout", "error"
            error = ProviderError(error_code, "Ollama no respondió a tiempo.")
            error.metrics = metrics
            raise error from None
        except httpx.RequestError:
            error_code, metrics["status"] = "unavailable", "error"
            error = ProviderError(error_code, "No se pudo mantener la conexión con Ollama local.")
            error.metrics = metrics
            raise error from None
        finally:
            metrics["totalSeconds"] = time.monotonic() - started
            metrics["error"] = error_code
            LOGGER.info("ollama_inference %s", json.dumps(metrics, ensure_ascii=False))
        yield "done", {
            "metrics": metrics,
            "status": metrics["status"],
            "finishReason": metrics["finishReason"],
            "truncated": metrics["truncated"],
        }

    @staticmethod
    def _finish(frame: dict, metrics: dict, experimental: bool) -> None:
        reason = frame.get("done_reason")
        duration = _seconds(frame, "eval_duration")
        tokens = _count(frame, "eval_count")
        metrics.update({
            "ollamaTotalSeconds": _seconds(frame, "total_duration"),
            "loadSeconds": _seconds(frame, "load_duration"),
            "generationSeconds": duration,
            "inputTokens": _count(frame, "prompt_eval_count"),
            "generatedTokens": tokens,
            "tokensPerSecond": tokens / duration if duration and tokens is not None else None,
            "finishReason": reason if reason in ("length", "stop") else None,
            "truncated": reason == "length",
        })
        if experimental:
            metrics["status"] = "experimental"
        elif reason == "length":
            metrics["status"] = "truncated"
        else:
            metrics["status"] = "complete" if reason == "stop" else "unverified"
