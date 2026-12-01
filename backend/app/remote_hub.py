"""Admission, quota accounting and verification shared by the remote adapters."""
import asyncio
from contextlib import aclosing
import logging
from pathlib import Path
import time

import httpx

from .config import Profile
from .ollama import ProviderError
from .policy import REMOTE_PROVIDERS
from .quota import QuotaDenied, QuotaLimits, QuotaManager, QuotaStorageError
from .remote import Remote
from .remote_policy import (
    ROOT, ROUTES, current_review, load_keys, read_approval, revoke_approval,
    write_approval, zero_route_price,
)

LOGGER = logging.getLogger("devlibrary.policy")
# App-side ceilings, deliberately below the published Groq and OpenRouter free
# limits. The account's own quota and billing controls remain authoritative.
LIMITS = QuotaLimits(2, 10, 6000, 40000)


def estimated_tokens(messages: list[dict[str, str]], profile: Profile) -> int:
    return 64 + sum(len(item["content"].encode("utf-8")) + 32 for item in messages) + profile.num_predict


class RemoteHub:
    def __init__(self, client: httpx.AsyncClient, root: Path = ROOT):
        self.client = client
        self.directory = root / ".devlibrary"
        self.suspended = set()
        try:
            self.keys = load_keys(root / ".env")
            self.config_valid = True
        except (OSError, ValueError):
            LOGGER.warning("remote_config_invalid")
            self.keys = {}
            self.config_valid = False
        self.quota = None
        if any(self._approved(route) for route in ROUTES.values()):
            try:
                self.quota = QuotaManager(self.directory / "quota.sqlite3")
            except QuotaStorageError:
                LOGGER.warning("remote_quota_unavailable")

    def close(self):
        if self.quota is not None:
            self.quota.close()

    def _approved(self, route) -> bool:
        key = self.keys.get(route.provider)
        return bool(route.provider not in self.suspended and key
                    and read_approval(self.directory, route, key, time.time()))

    def state(self, route) -> tuple[str | None, dict | None]:
        if not self.config_valid:
            return "invalid_configuration", None
        if not self._approved(route):
            return "zero_budget_policy", None
        if self.quota is None:
            return "quota_storage", None
        try:
            state = self.quota.status(route.provider, LIMITS)
        except QuotaStorageError:
            return "quota_storage", None
        return (None if state["available"] else "quota"), state

    def ready(self):
        return next((route for route in ROUTES.values() if self.state(route)[0] is None), None)

    def model_rows(self):
        rows = []
        for route in ROUTES.values():
            reason, quota = self.state(route)
            approved = self._approved(route)
            rows.append({
                "id": route.id if approved or route.approval_name == route.id else route.provider,
                "provider": route.provider, "model": route.model if approved else None,
                "candidate": route.model, "label": REMOTE_PROVIDERS[route.provider], "local": False,
                "available": reason is None, "zeroCostVerified": approved,
                "disabledReason": reason, "profiles": ["ECO", "BALANCED"],
                "quota": quota, "privacy": "external",
                "configuration": ("verified" if approved else
                                  "verification_required" if route.provider in self.keys else "missing_key"),
            })
        return rows

    async def stream(self, route, profile_name, profile, messages):
        if ROUTES.get(route.id) != route or not self._approved(route) or self.quota is None:
            raise ProviderError("policy", "La ruta remota requiere verificación de cuenta gratuita vigente.")
        try:
            reservation = self.quota.reserve(route.provider, LIMITS, estimated_tokens(messages, profile))
        except QuotaDenied as exc:
            error = ProviderError("quota", "La cuota local u operativa del proveedor no está disponible.")
            error.retry_after = exc.retry_after
            raise error from None
        except QuotaStorageError:
            raise ProviderError("policy", "No se pudo verificar el estado de cuota local.") from None

        adapter = Remote(self.client, route.provider, self.keys[route.provider])
        actual = None
        error_code = None
        retry_after = None
        terminal = None
        try:
            async with aclosing(adapter.stream(
                route.model, profile_name, profile, messages,
                operator=route.operator, expected_revision=route.revision,
            )) as stream:
                async for kind, payload in stream:
                    if kind == "done":
                        metrics = payload["metrics"]
                        counts = [metrics.get("inputTokens"), metrics.get("generatedTokens")]
                        total = metrics.get("totalTokens")
                        if type(total) is int and total >= 0:
                            actual = total
                        elif route.provider != "gemini" and all(type(value) is int and value >= 0 for value in counts):
                            actual = sum(counts)
                        terminal = payload
                    else:
                        yield kind, payload
        except ProviderError as error:
            error_code = error.code
            if error_code in {"policy", "auth"}:
                self.suspended.add(route.provider)
                try:
                    for approved in ROUTES.values():
                        if approved.provider == route.provider:
                            try:
                                revoke_approval(self.directory, approved.approval_name)
                            except FileNotFoundError:
                                pass
                except (OSError, ValueError):
                    LOGGER.warning("remote_approval_revocation_failed")
            retry_after = getattr(error, "retry_after", None)
            if error_code == "quota" and retry_after is None:
                rates = getattr(error, "rate_limits", {})
                retry_after = max((value for name, value in rates.items()
                                   if name.endswith("ResetSeconds")), default=None)
            raise
        except (asyncio.CancelledError, GeneratorExit):
            error_code = "cancelled"
            raise
        finally:
            try:
                self.quota.finish(reservation, actual, error_code=error_code, retry_after=retry_after)
            except QuotaStorageError:
                LOGGER.warning("remote_quota_persistence_failed")
        if terminal is not None:
            yield "done", terminal


async def verify_provider(provider: str, *, confirmed: bool, root: Path = ROOT, transport=None, route_id: str | None = None) -> str:
    """Verify authenticated metadata without generation and record local approval."""
    if not confirmed or not current_review(time.time()):
        raise ProviderError("policy", "Se requiere confirmar la cuenta gratuita y revisar los precios vigentes.")
    key = load_keys(root / ".env").get(provider)
    if not key:
        raise ProviderError("auth", "Falta la clave del proveedor en el archivo local.")
    route = ROUTES.get(route_id) if route_id else next(item for item in ROUTES.values() if item.provider == provider)
    if route is None or route.provider != provider:
        raise ProviderError("policy", "Ruta de verificacion no autorizada.")
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=8, transport=transport) as client:
        async with asyncio.timeout(15):
            adapter = Remote(client, provider, key)
            metadata = await adapter.check_model(route.model)
            if provider == "openrouter":
                key_data = await adapter.check_key()
                remaining = key_data.get("freeDailyRemaining")
                if (metadata.get("routedModel") != route.revision
                        or not zero_route_price(metadata.get("pricing"), route=route)
                        or metadata.get("supportsImplicitCaching") is not False
                        or key_data.get("isFreeTier") is not True
                        or key_data.get("isStandardKey") is not True
                        or type(remaining) is not int or remaining <= 0
                        or not await adapter.check_zero_credits()):
                    raise ProviderError("policy", "OpenRouter no acredita costo cero y operador fijo para esta cuenta y ruta.")
    write_approval(root / ".devlibrary", route, key)
    return route.model
