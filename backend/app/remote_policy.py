"""Reviewed text-only routes and account-bound admission records."""
import hashlib
import hmac
import json
import logging
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType

from .policy import REMOTE_PROVIDERS

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".devlibrary"
KEY_NAMES = {provider: provider.upper() + "_API_KEY" for provider in REMOTE_PROVIDERS}
KEY_PATTERN = re.compile(r"[A-Za-z0-9_.-]{16,512}")
REVIEWED_AT = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
REVIEW_SECONDS = 30 * 86400
APPROVAL_SECONDS = 86400
LOGGER = logging.getLogger("devlibrary.policy")


@dataclass(frozen=True)
class RemoteRoute:
    id: str
    provider: str
    model: str
    author: str
    source: str
    operator: str | None = None
    revision: str | None = None
    operator_name: str | None = None

    @property
    def approval_name(self) -> str:
        return self.id if self.id in {"openrouter-gemma31", "openrouter-flint"} else self.provider


ROUTES = MappingProxyType({route.id: route for route in (
    RemoteRoute("gemini-flash-lite", "gemini", "gemini-3.1-flash-lite", "Google",
                "https://aistudio.google.com/docs/pricing#gemini-3.1-flash-lite"),
    RemoteRoute("groq-qwen", "groq", "qwen/qwen3.8-27b", "Qwen",
                "https://console.groq.com/docs/rate-limits#rate-limits"),
    RemoteRoute("openrouter-gemma", "openrouter", "google/gemma-4-26b-a4b-it:free", "Google",
                "https://openrouter.ai/google/gemma-4-26b-a4b-it:free",
                "google-ai-studio", "google/gemma-4-26b-a4b-it-20260403:free", "Google AI Studio"),
    RemoteRoute("openrouter-gemma31", "openrouter", "google/gemma-4-31b-it:free", "Google",
                "https://openrouter.ai/google/gemma-4-31b-it:free",
                "google-ai-studio", "google/gemma-4-31b-it-20260402:free", "Google AI Studio"),
    RemoteRoute("openrouter-flint", "openrouter", "recursive/flint-v1.1:free", "Recursive",
                "https://openrouter.ai/recursive/flint-v1.1:free",
                "recursive/bf16", "recursive/flint-v1.1-20261202:free", "Recursive"),
)})


def private_read(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("Se requiere un archivo privado con permisos 0600.")
        raw = file.read(8193)
    if len(raw) > 8192:
        raise ValueError("Archivo de configuración demasiado grande.")
    return raw.decode("utf-8")


def load_keys(path: Path) -> dict[str, str]:
    try:
        raw = private_read(path)
    except FileNotFoundError:
        return {}
    values = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if (not sep or name not in KEY_NAMES.values() or name in values
                or (value and not KEY_PATTERN.fullmatch(value))):
            raise ValueError("Formato inválido en el archivo de credenciales.")
        values[name] = value
    return {provider: values[name] for provider, name in KEY_NAMES.items() if values.get(name)}


def _state_directory(directory: Path):
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("El directorio privado requiere permisos 0700.")


def _payload(route: RemoteRoute, checked_at: int) -> dict:
    return {
        "v": 1, "provider": route.provider, "model": route.model, "author": route.author,
        "operator": route.operator, "revision": route.revision, "source": route.source,
        "reviewedAt": REVIEWED_AT, "checkedAt": checked_at,
    }


def _signature(payload: dict, key: str) -> str:
    content = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(key.encode(), content, hashlib.sha256).hexdigest()


def current_review(now: float) -> bool:
    return REVIEWED_AT <= now < REVIEWED_AT + REVIEW_SECONDS


def read_approval(directory: Path, route: RemoteRoute, key: str, now: float) -> bool:
    if not current_review(now):
        return False
    try:
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            return False
        record = json.loads(private_read(directory / f"{route.approval_name}.json"))
        checked_at = record.get("checkedAt") if isinstance(record, dict) else None
        if type(checked_at) is not int or not max(REVIEWED_AT, now - APPROVAL_SECONDS) <= checked_at <= now:
            return False
        payload = _payload(route, checked_at)
        return record == {**payload, "signature": _signature(payload, key)}
    except (OSError, ValueError, RecursionError):
        return False


def write_approval(directory: Path, route: RemoteRoute, key: str):
    now = time.time()
    if not current_review(now):
        raise ValueError("Revisión de condiciones gratuitas vencida.")
    _state_directory(directory)
    payload = _payload(route, int(now))
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        path = Path(out.name)
        try:
            json.dump({**payload, "signature": _signature(payload, key)}, out)
            out.flush()
            os.fsync(out.fileno())
            path.replace(directory / f"{route.approval_name}.json")
        finally:
            path.unlink(missing_ok=True)


def revoke_approval(directory: Path, provider: str):
    _state_directory(directory)
    (directory / f"{provider}.json").replace(directory / f"{provider}.revoked")


def zero_route_price(prices: object, *, route: RemoteRoute | None = None) -> bool:
    required = {"prompt", "completion", "request"}
    # The official Free Models FAQ explicitly rules out billing for listed
    # variants: https://openrouter.ai/collections/free-models/#frequently-asked-questions
    # Applies only to the exact pinned, reviewed routes; an explicit charge
    # (or a nonnumeric value) never passes, including in the request field.
    if route is not None and route.id in {"openrouter-gemma", "openrouter-gemma31", "openrouter-flint"} and ROUTES.get(route.id) == route:
        required.remove("request")
    if not isinstance(prices, dict) or not required <= prices.keys():
        return False
    try:
        return all(
            (isinstance(value, str) or type(value) in (int, float))
            and len(str(value)) <= 32 and Decimal(str(value)).is_zero()
            for field, value in prices.items() if field != "discount"
        )
    except InvalidOperation:
        return False
