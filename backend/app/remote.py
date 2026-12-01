"""Credential-scoped HTTP adapters. Remote admission belongs to the router."""

import asyncio
import json
import math
import re
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime

import httpx

from .config import Profile
from .ollama import ProviderError
from .remote_policy import ROUTES, zero_route_price

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
GROQ = "https://api.groq.com/openai/v1"
OPENROUTER = "https://openrouter.ai/api/v1"
OPENROUTER_ROUTES = {route.model: route for route in ROUTES.values() if route.provider == "openrouter"}
MAX_EVENT = 1 << 20
MAX_ANSWER = 1 << 18
MAX_METADATA = 1 << 20
_SEGMENT = r"[a-z0-9][a-z0-9._-]{0,79}"
_FORBIDDEN = re.compile(r"(?:^|[/._-])(?:openai|gpt|chatgpt|codex|o[1345])(?:$|[/._:-])")
_DURATION = re.compile(
    r"(?:(?P<d>\d{1,3})d)?(?:(?P<h>\d{1,3})h)?(?:(?P<m>\d{1,3})m)?"
    r"(?:(?P<s>\d{1,5}(?:\.\d{1,3})?)s)?"
)


class RemoteError(ProviderError):
    def __init__(self, code, message, *, retry_after=None, rate_limits=None):
        super().__init__(code, message)
        self.retry_after = retry_after
        self.rate_limits = rate_limits or {}


def _model_is_valid(provider: str, model: str) -> bool:
    if not isinstance(model, str) or not model or ".." in model or _FORBIDDEN.search(model):
        return False
    if provider == "gemini":
        return bool(re.fullmatch(r"gemini-[0-9][a-z0-9.-]{0,78}", model))
    if provider == "groq":
        return bool(re.fullmatch(rf"(?:{_SEGMENT}/)?{_SEGMENT}", model))
    return bool(re.fullmatch(rf"{_SEGMENT}/{_SEGMENT}:free", model)) and not model.startswith("openrouter/")


def _number(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**63 else None


def _header_number(value: str | None) -> int | None:
    return int(value) if value and re.fullmatch(r"[0-9]{1,12}", value) else None


def _seconds(value: object) -> float | None:
    if type(value) not in (int, float) or not 0 <= value <= 1e8:
        return None
    return float(value)


def _retry_after(value: str | None) -> float | None:
    if not value or len(value) > 80:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) and 0 <= number <= 1e8 else None
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            return _seconds(max(0.0, (date - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            return None


def _duration(value: str | None) -> float | None:
    match = _DURATION.fullmatch(value) if value else None
    if not match:
        return None
    factors = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(float(match[key] or 0) * factor for key, factor in factors.items())


def _rate_limits(provider: str, headers: httpx.Headers) -> dict:
    if provider != "groq":
        return {}
    limits = {
        "requestsPerDayLimit": _header_number(headers.get("x-ratelimit-limit-requests")),
        "requestsPerDayRemaining": _header_number(headers.get("x-ratelimit-remaining-requests")),
        "requestsPerDayResetSeconds": _duration(headers.get("x-ratelimit-reset-requests")),
        "tokensPerMinuteLimit": _header_number(headers.get("x-ratelimit-limit-tokens")),
        "tokensPerMinuteRemaining": _header_number(headers.get("x-ratelimit-remaining-tokens")),
        "tokensPerMinuteResetSeconds": _duration(headers.get("x-ratelimit-reset-tokens")),
    }
    return {name: value for name, value in limits.items() if value is not None}


def _quota_delay(explicit: float | None, limits: dict) -> float | None:
    if explicit is not None:
        return explicit
    known = [
        limits[category + "ResetSeconds"]
        for category in ("requestsPerDay", "tokensPerMinute")
        if limits.get(category + "Remaining") == 0 and category + "ResetSeconds" in limits
    ]
    return max(known) if known else None


def _error(status: int, *, retry_after=None, rate_limits=None) -> RemoteError:
    if status in (401, 403):
        code, message = "auth", "El proveedor rechazó la autenticación o el permiso del modelo."
    elif status == 402:
        code, message = "policy", "La ruta remota exige facturación y se bloqueó."
    elif status == 429:
        code, message = "quota", "La cuota del proveedor remoto está agotada temporalmente."
        retry_after = _quota_delay(retry_after, rate_limits or {})
    elif status in (404, 503):
        code, message = "unavailable", "El modelo remoto no está disponible."
    elif status in (408, 504):
        code, message = "timeout", "El proveedor remoto no respondió a tiempo."
    elif status == 400:
        code, message = "invalid_model", "El proveedor rechazó el modelo o la configuración."
    else:
        code, message = "upstream", "El proveedor remoto rechazó o interrumpió la solicitud."
    return RemoteError(code, message, retry_after=retry_after, rate_limits=rate_limits)


def _invalid() -> RemoteError:
    return RemoteError("invalid_response", "El proveedor remoto devolvió datos no válidos.")


def _object(raw: bytes | bytearray) -> dict:
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        raise _invalid() from None
    if not isinstance(parsed, dict):
        raise _invalid()
    return parsed


def _safe_version(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:/-]{1,160}", value) else None


async def _read_json(response: httpx.Response) -> dict:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > MAX_METADATA:
            raise _invalid()
        body.extend(chunk)
    return _object(body)


async def _sse(response: httpx.Response) -> AsyncIterator[dict | None]:
    pending = bytearray()
    data = bytearray()
    async for chunk in response.aiter_bytes():
        lines = chunk.split(b"\n")
        for part in lines[:-1]:
            if len(pending) + len(part) > MAX_EVENT:
                raise _invalid()
            pending.extend(part)
            line = pending.removesuffix(b"\r")
            pending.clear()
            if not line and data:
                payload = bytes(data).strip()
                data.clear()
                if not payload:
                    continue
                if payload == b"[DONE]":
                    yield None
                    return
                yield _object(payload)
            elif line.startswith(b"data:"):
                if len(data) + len(line) + 1 > MAX_EVENT:
                    raise _invalid()
                data.extend(line[5:].removeprefix(b" "))
                data.extend(b"\n")
        if len(pending) + len(lines[-1]) > MAX_EVENT:
            raise _invalid()
        pending.extend(lines[-1])
    if pending or data:
        raise RemoteError("incomplete_stream", "El proveedor remoto cerró un evento sin terminar.")


def _gemini_piece(frame: dict) -> tuple[str, str | None]:
    feedback = frame.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason") not in (None, "BLOCK_REASON_UNSPECIFIED"):
        raise RemoteError("content_filtered", "El proveedor remoto bloqueó el contenido.")
    candidates = frame.get("candidates", [])
    if not isinstance(candidates, list) or len(candidates) > 1:
        raise _invalid()
    if not candidates:
        return "", None
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise _invalid()
    content = candidate.get("content") or {}
    if not isinstance(content, dict) or not isinstance(content.get("parts", []), list):
        raise _invalid()
    pieces = []
    for part in content.get("parts", []):
        if not isinstance(part, dict):
            raise _invalid()
        if part.get("thought"):
            continue
        if any(name in part for name in ("functionCall", "functionResponse", "executableCode", "codeExecutionResult")):
            raise RemoteError("policy", "El proveedor remoto intentó activar una herramienta.")
        text = part.get("text", "")
        if not isinstance(text, str):
            raise _invalid()
        pieces.append(text)
    finish = candidate.get("finishReason")
    if finish == "FINISH_REASON_UNSPECIFIED":
        finish = None
    return "".join(pieces), finish


def _chat_piece(frame: dict) -> tuple[str, str | None]:
    choices = frame.get("choices", [])
    if not isinstance(choices, list) or len(choices) > 1:
        raise _invalid()
    if not choices:
        return "", None
    choice = choices[0]
    if not isinstance(choice, dict):
        raise _invalid()
    message = choice.get("delta") or choice.get("message") or {}
    if not isinstance(message, dict):
        raise _invalid()
    if message.get("tool_calls") or message.get("function_call"):
        raise RemoteError("policy", "El proveedor remoto intentó activar una herramienta.")
    text = message.get("content")
    if text is not None and not isinstance(text, str):
        raise _invalid()
    return text or "", choice.get("finish_reason")


def _duration_and_usage(metrics: dict, frame: dict, provider: str) -> None:
    if provider == "gemini":
        usage = frame.get("usageMetadata")
        if not isinstance(usage, dict):
            return
        names = {"inputTokens": "promptTokenCount", "generatedTokens": "candidatesTokenCount",
                 "reasoningTokens": "thoughtsTokenCount", "totalTokens": "totalTokenCount"}
    else:
        extra = frame.get("x_groq")
        fallback = extra.get("usage") if isinstance(extra, dict) else None
        usage = frame.get("usage") or fallback
        if not isinstance(usage, dict):
            return
        if provider == "openrouter" and "cost" in usage:
            try:
                is_zero = Decimal(str(usage["cost"])).is_zero()
            except (InvalidOperation, ValueError):
                is_zero = False
            if not is_zero:
                raise RemoteError("policy", "El proveedor informó un costo incompatible con ZERO COST.")
        names = {"inputTokens": "prompt_tokens", "generatedTokens": "completion_tokens",
                 "totalTokens": "total_tokens"}
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict) and (reasoning := _number(details.get("reasoning_tokens"))) is not None:
            metrics["reasoningTokens"] = reasoning
        if (duration := _seconds(usage.get("completion_time"))) is not None:
            metrics["generationSeconds"] = duration
    for target, key in names.items():
        if (value := _number(usage.get(key))) is not None:
            metrics[target] = value


def _finish(reason: object) -> str | None:
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise _invalid()
    if reason in {"STOP", "stop"}:
        return "stop"
    if reason in {"MAX_TOKENS", "length"}:
        return "length"
    if reason in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "content_filter"}:
        raise RemoteError("content_filtered", "El proveedor remoto bloqueó el contenido.")
    if reason in {"tool_calls", "function_call", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"}:
        raise RemoteError("policy", "El proveedor remoto intentó activar una herramienta.")
    if reason == "error":
        raise _error(502)
    return "other"


class Remote:
    """SSE and GET metadata for exactly three provider origins."""

    def __init__(self, client: httpx.AsyncClient, provider: str, api_key: str, *, timeout=45.0):
        if provider not in {"gemini", "groq", "openrouter"}:
            raise RemoteError("policy", "El proveedor remoto no está autorizado.")
        self.client = client
        self.provider = provider
        self._key = api_key
        self._timeout = timeout

    def _model(self, model: str) -> None:
        if not _model_is_valid(self.provider, model):
            raise RemoteError("policy", "El modelo remoto no corresponde a una ruta fija autorizada.")

    def _headers(self, accept: str) -> dict:
        if not isinstance(self._key, str) or not re.fullmatch(r"[\x21-\x7e]{1,1024}", self._key):
            raise RemoteError("auth", "Falta una credencial de proveedor válida.")
        auth = {"x-goog-api-key": self._key} if self.provider == "gemini" else {
            "Authorization": f"Bearer {self._key}"
        }
        return {**auth, "Accept": accept}

    async def _get(self, url: str) -> dict:
        try:
            async with asyncio.timeout(min(8, self._timeout)):
                async with self.client.stream(
                    "GET", url, headers=self._headers("application/json"), follow_redirects=False,
                ) as response:
                    self._check_http(response)
                    return await _read_json(response)
        except (TimeoutError, httpx.TimeoutException):
            raise _error(504) from None
        except httpx.RequestError:
            raise _error(503) from None

    def _check_http(self, response: httpx.Response) -> None:
        if not response.is_success:
            raise _error(
                response.status_code,
                retry_after=_retry_after(response.headers.get("retry-after")),
                rate_limits=_rate_limits(self.provider, response.headers),
            )

    async def check_model(self, model: str) -> dict:
        self._model(model)
        if self.provider == "gemini":
            data = await self._get(f"{GEMINI}/{model}")
            methods = data.get("supportedGenerationMethods")
            if data.get("name") != f"models/{model}" or not isinstance(methods, list) or "generateContent" not in methods:
                raise _invalid()
            return {
                "model": model, "version": _safe_version(data.get("version")),
                "contextTokens": _number(data.get("inputTokenLimit")),
                "maxOutputTokens": _number(data.get("outputTokenLimit")),
            }
        if self.provider == "groq":
            rows = (await self._get(f"{GROQ}/models")).get("data")
            if not isinstance(rows, list):
                raise _invalid()
            matches = [row for row in rows if isinstance(row, dict) and row.get("id") == model]
            if len(matches) != 1 or matches[0].get("active") is False:
                raise RemoteError("unavailable", "El modelo remoto no está disponible para la cuenta.")
            data = matches[0]
            return {
                "model": model, "owner": _safe_version(data.get("owned_by")),
                "contextTokens": _number(data.get("context_window")),
                "maxOutputTokens": _number(data.get("max_completion_tokens")),
            }
        route = OPENROUTER_ROUTES.get(model)
        if route is None:
            raise RemoteError("policy", "Modelo de OpenRouter no autorizado.")
        return await self.check_route(model, route.operator)

    async def check_key(self) -> dict:
        if self.provider != "openrouter":
            raise RemoteError("policy", "El proveedor no expone este tipo de metadatos de cuenta.")
        details = (await self._get(f"{OPENROUTER}/key")).get("data")
        if not isinstance(details, dict) or type(details.get("is_free_tier")) is not bool:
            raise _invalid()
        quota = details.get("free_model_daily_requests")
        return {
            "isFreeTier": details["is_free_tier"],
            "isStandardKey": all(details.get(name) is False for name in ("is_management_key", "is_provisioning_key")),
            "freeDailyRemaining": _number(quota.get("remaining")) if isinstance(quota, dict) else None,
            "freeDailyLimit": _number(quota.get("limit")) if isinstance(quota, dict) else None,
        }

    async def check_zero_credits(self) -> bool:
        if self.provider != "openrouter":
            return False
        data = (await self._get(f"{OPENROUTER}/credits")).get("data")
        return isinstance(data, dict) and all(
            type(data.get(field)) in (int, float) and data[field] == 0
            for field in ("total_credits", "total_usage")
        )

    async def check_route(self, model: str, operator: str) -> dict:
        self._model(model)
        approved = OPENROUTER_ROUTES.get(model)
        if self.provider != "openrouter" or approved is None or operator != approved.operator:
            raise RemoteError("policy", "El operador de inferencia no está autorizado.")
        data = (await self._get(f"{OPENROUTER}/models/{model}/endpoints")).get("data")
        if not isinstance(data, dict) or data.get("id") != model or not isinstance(data.get("endpoints"), list):
            raise _invalid()
        routes = [row for row in data["endpoints"] if isinstance(row, dict)
                  and row.get("tag") == operator and row.get("model_id") == model]
        if len(routes) != 1:
            raise RemoteError("unavailable", "La ruta fija de OpenRouter no está disponible.")
        route = routes[0]
        if (type(route.get("status")) is not int or route["status"] != 0 or
                route.get("provider_name") != approved.operator_name or not isinstance(route.get("pricing"), dict)):
            raise RemoteError("policy", "No se pudo verificar la ruta fija de OpenRouter.")
        if any(not isinstance(name, str) or not re.fullmatch(r"[a-z_]{1,32}", name)
               or not (type(value) in (int, float) or isinstance(value, str) and len(value) < 40)
               for name, value in route["pricing"].items()):
            raise RemoteError("policy", "OpenRouter no acreditó todos los componentes de precio.")
        label = route.get("name")
        revision = label.rpartition(" | ")[2] if isinstance(label, str) else ""
        caching = route.get("supports_implicit_caching")
        return {
            "model": model, "operator": operator, "routedModel": _safe_version(revision),
            "pricing": route["pricing"],
            "contextTokens": _number(route.get("context_length")),
            "maxOutputTokens": _number(route.get("max_completion_tokens")),
            "supportsImplicitCaching": caching if type(caching) is bool else None,
        }

    def _request(self, model, profile, messages, operator):
        if self.provider == "gemini":
            system = [{"text": item["content"]} for item in messages if item["role"] == "system"]
            contents = [
                {"role": "model" if item["role"] == "assistant" else "user", "parts": [{"text": item["content"]}]}
                for item in messages if item["role"] != "system"
            ]
            body = {
                "contents": contents,
                "generationConfig": {
                    "candidateCount": 1, "maxOutputTokens": profile.num_predict,
                    "temperature": profile.temperature,
                    "thinkingConfig": {"thinkingLevel": "MINIMAL", "includeThoughts": False},
                },
            }
            if system:
                body["systemInstruction"] = {"parts": system}
            return f"{GEMINI}/{model}:streamGenerateContent", {"alt": "sse"}, body
        body = {
            "model": model, "messages": messages, "stream": True, "temperature": profile.temperature,
            "tool_choice": "none",
        }
        if self.provider == "groq":
            body.update(max_completion_tokens=profile.num_predict, service_tier="on_demand",
                        reasoning_effort="none", include_reasoning=False, stream_options={"include_usage": True})
            return f"{GROQ}/chat/completions", None, body
        approved = OPENROUTER_ROUTES.get(model)
        if approved is None or operator != approved.operator:
            raise RemoteError("policy", "Falta el operador fijo autorizado de OpenRouter.")
        body.update(
            max_tokens=profile.num_predict,
            provider={
                "only": [operator], "allow_fallbacks": False, "require_parameters": True,
                "max_price": {"prompt": 0, "completion": 0, "request": 0}, "data_collection": "deny",
            },
            reasoning={"exclude": True, "enabled": False},
            stream_options={"include_usage": True},
        )
        if approved.id == "openrouter-flint":
            # Flint requires reasoning for this endpoint. Never expose it.
            body.pop("tool_choice", None)
            body["reasoning"] = {"exclude": True}
            body["model"] = approved.revision
        return f"{OPENROUTER}/chat/completions", None, body

    async def _frames(self, url, params, body, rates) -> AsyncIterator[dict | None]:
        async with self.client.stream(
            "POST", url, params=params, headers=self._headers("text/event-stream"),
            json=body, follow_redirects=False,
        ) as response:
            self._check_http(response)
            if response.headers.get("content-type", "").partition(";")[0].strip().lower() != "text/event-stream":
                raise _invalid()
            rates.update(_rate_limits(self.provider, response.headers))
            if (delay := _retry_after(response.headers.get("retry-after"))) is not None:
                rates["retryAfterSeconds"] = delay
            async for frame in _sse(response):
                yield frame

    async def stream(
        self, model: str, profile_name: str, profile: Profile, messages: list[dict[str, str]],
        *, operator: str | None = None, expected_revision: str | None = None,
    ) -> AsyncIterator[tuple[str, dict]]:
        self._model(model)
        if expected_revision is not None and not _model_is_valid(self.provider, expected_revision):
            raise RemoteError("policy", "No se verificó la revisión del modelo remoto.")
        if self.provider != "openrouter" and operator is not None:
            raise RemoteError("policy", "El proveedor directo no acepta un operador intermediario.")
        url, params, body = self._request(model, profile, messages, operator)
        normalized_flint = self.provider == "openrouter" and model == ROUTES["openrouter-flint"].model
        if normalized_flint:
            approved = ROUTES["openrouter-flint"]
            route_metadata = await self.check_route(model, operator)
            if (expected_revision != approved.revision or body["model"] != approved.revision
                    or route_metadata.get("routedModel") != approved.revision
                    or route_metadata.get("supportsImplicitCaching") is not False
                    or not zero_route_price(route_metadata.get("pricing"), route=approved)):
                raise RemoteError("policy", "La revision fija de Flint ya no coincide.")
        start = time.monotonic()
        deadline = asyncio.get_running_loop().time() + self._timeout
        rates = {}
        metrics = {
            "provider": self.provider, "model": model, "profile": profile_name, "totalSeconds": None,
            "ttftSeconds": None, "inputTokens": None, "generatedTokens": None, "totalTokens": None,
            "reasoningTokens": None, "generationSeconds": None, "tokensPerSecond": None, "rateLimits": rates,
            "finishReason": None, "status": "error", "truncated": False, "error": None,
        }
        finish = None
        total_bytes = 0
        terminated = False
        identified = False
        operator_verified = self.provider != "openrouter"
        gemini = self.provider == "gemini"
        try:
            async with aclosing(self._frames(url, params, body, rates)) as frames:
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            frame = await anext(frames)
                    except StopAsyncIteration:
                        break
                    if frame is None:
                        terminated = True
                        break
                    error = frame.get("error")
                    if error is not None:
                        status = error.get("code") if isinstance(error, dict) else None
                        raise _error(status, retry_after=rates.get("retryAfterSeconds"), rate_limits=rates)
                    effective = frame.get("modelVersion" if gemini else "model")
                    if effective is not None:
                        if effective != (expected_revision or model) and not (normalized_flint and effective == model):
                            raise RemoteError("policy", "El proveedor cambió el modelo solicitado.")
                        identified = True
                    remote_operator = frame.get("provider")
                    if self.provider == "openrouter" and remote_operator is not None:
                        if remote_operator not in (operator, OPENROUTER_ROUTES[model].operator_name):
                            raise RemoteError("policy", "El proveedor cambió el operador de inferencia.")
                        operator_verified = True
                    _duration_and_usage(metrics, frame, self.provider)
                    text, reason = (_gemini_piece if gemini else _chat_piece)(frame)
                    current = _finish(reason)
                    if current is not None:
                        if finish is not None and finish != current:
                            raise _invalid()
                        finish = current
                    if text:
                        if not identified or not operator_verified:
                            raise RemoteError("policy", "Faltan datos para comprobar la identidad de la respuesta.")
                        try:
                            total_bytes += len(text.encode("utf-8"))
                        except UnicodeEncodeError:
                            raise _invalid() from None
                        if total_bytes > MAX_ANSWER:
                            raise _invalid()
                        if metrics["ttftSeconds"] is None and text.strip():
                            metrics["ttftSeconds"] = time.monotonic() - start
                        yield "delta", {"text": text}
            if finish is None or not (gemini or terminated):
                raise RemoteError("incomplete_stream", "El proveedor remoto cerró el flujo sin confirmar el final.")
            if not identified or not operator_verified:
                raise RemoteError("policy", "Faltan datos para comprobar la identidad de la respuesta.")
            metrics["finishReason"] = finish
            metrics["truncated"] = finish == "length"
            metrics["status"] = (
                "truncated" if finish == "length" else
                "complete" if finish == "stop" and metrics["ttftSeconds"] is not None else "unverified"
            )
            if metrics["generationSeconds"] and metrics["generatedTokens"] is not None:
                metrics["tokensPerSecond"] = metrics["generatedTokens"] / metrics["generationSeconds"]
        except (TimeoutError, httpx.TimeoutException, httpx.RequestError) as failure:
            timed_out = isinstance(failure, (TimeoutError, httpx.TimeoutException))
            error = _error(504 if timed_out else 503)
            error.metrics = metrics
            metrics["error"] = error.code
            raise error from None
        except RemoteError as error:
            error.metrics = metrics
            metrics["error"] = error.code
            if error.rate_limits:
                rates.update(error.rate_limits)
            raise
        except (asyncio.CancelledError, GeneratorExit):
            metrics["status"], metrics["error"] = "cancelled", "cancelled"
            raise
        finally:
            metrics["totalSeconds"] = time.monotonic() - start
        yield "done", {
            "metrics": metrics, "status": metrics["status"],
            "finishReason": metrics["finishReason"], "truncated": metrics["truncated"],
        }
