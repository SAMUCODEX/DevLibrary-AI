"""Persistent local accounting and circuit breaking for approved remote routes."""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import sqlite3
import stat
import time
from typing import Callable

from .policy import REMOTE_PROVIDERS

MINUTE = 60
DAY = 24 * 60 * 60
_TRANSIENT = {"upstream", "timeout", "unavailable", "incomplete_stream", "invalid_response"}
_STORAGE_MESSAGE = "El estado privado de cuotas no está disponible."
_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    started REAL NOT NULL,
    estimate INTEGER NOT NULL,
    actual INTEGER,
    settled INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS usage_provider_started ON usage(provider, started);
CREATE TABLE IF NOT EXISTS circuit (
    provider TEXT PRIMARY KEY,
    quota_until REAL NOT NULL,
    failures INTEGER NOT NULL,
    circuit_until REAL NOT NULL,
    probe_id INTEGER
);
"""


class QuotaStorageError(RuntimeError):
    """Remote inference must remain blocked when quota state is unsafe."""


class QuotaDenied(RuntimeError):
    def __init__(self, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True)
class QuotaLimits:
    requests_per_minute: int
    requests_per_day: int
    tokens_per_minute: int
    tokens_per_day: int

    def __post_init__(self):
        if any(type(value) is not int or not 0 < value <= 2**31 - 1 for value in (
            self.requests_per_minute, self.requests_per_day, self.tokens_per_minute, self.tokens_per_day,
        )):
            raise ValueError("Se requieren límites de cuota positivos y verificados.")


@dataclass(frozen=True)
class Reservation:
    provider: str
    id: int


@dataclass(frozen=True)
class _Circuit:
    quota_until: float = 0
    failures: int = 0
    circuit_until: float = 0
    probe_id: int | None = None

    def blocked(self, now: float) -> tuple[str | None, int | None]:
        until = max(self.quota_until, self.circuit_until)
        if until <= now:
            return None, None
        code = "quota" if until == self.quota_until else "circuit_open"
        return code, math.ceil(until - now)


def _private_file(path: Path) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    folder = path.parent.lstat()
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid != os.geteuid() or folder.st_mode & 0o077:
        raise QuotaStorageError(_STORAGE_MESSAGE)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        file = os.fstat(fd)
        if (not stat.S_ISREG(file.st_mode) or file.st_uid != os.geteuid()
                or file.st_mode & 0o077 or file.st_nlink != 1):
            raise QuotaStorageError(_STORAGE_MESSAGE)
        # SQLite may recover a prior journal during open.
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                sidecar = path.with_name(path.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(sidecar.st_mode) or sidecar.st_uid != os.geteuid()
                    or sidecar.st_mode & 0o077 or sidecar.st_nlink != 1):
                raise QuotaStorageError(_STORAGE_MESSAGE)
    finally:
        os.close(fd)


class QuotaManager:
    """One synchronous account-level ledger per process, with rolling windows."""

    def __init__(
        self, path: Path | None = None, *, clock: Callable[[], float] = time.time,
        failure_threshold: int = 3, circuit_seconds: int = 60, probe_seconds: int = 180,
    ):
        if min(failure_threshold, circuit_seconds, probe_seconds) < 1:
            raise ValueError("Los límites del circuito deben ser positivos.")
        self._clock = clock
        self._failure_threshold = failure_threshold
        self._circuit_seconds = circuit_seconds
        self._probe_seconds = probe_seconds
        db = None
        try:
            if path is not None:
                _private_file(path)
            db = sqlite3.connect(path if path is not None else ":memory:", timeout=0.1)
            db.executescript(_SCHEMA)
        except (sqlite3.Error, OSError):
            if db is not None:
                db.close()
            raise QuotaStorageError(_STORAGE_MESSAGE) from None
        self._db = db

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _validate_provider(provider: str) -> None:
        if provider not in REMOTE_PROVIDERS:
            raise ValueError("Proveedor remoto fuera de la lista autorizada.")

    def _circuit(self, provider: str) -> _Circuit:
        row = self._db.execute(
            "SELECT quota_until, failures, circuit_until, probe_id FROM circuit WHERE provider = ?",
            (provider,),
        ).fetchone()
        return _Circuit(*row) if row else _Circuit()

    def _save_circuit(self, provider: str, state: _Circuit) -> None:
        self._db.execute(
            """INSERT INTO circuit VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(provider) DO UPDATE SET quota_until=excluded.quota_until,
               failures=excluded.failures, circuit_until=excluded.circuit_until, probe_id=excluded.probe_id""",
            (provider, state.quota_until, state.failures, state.circuit_until, state.probe_id),
        )

    def _window(self, provider: str, cutoff: float, request_limit: int, token_limit: int) -> tuple[dict, float | None]:
        requests, observed, estimated, unknown, earliest = self._db.execute(
            """SELECT COUNT(*), COALESCE(SUM(actual), 0),
                      COALESCE(SUM(CASE WHEN actual IS NULL THEN estimate ELSE 0 END), 0),
                      COALESCE(SUM(CASE WHEN actual IS NULL THEN 1 ELSE 0 END), 0), MIN(started)
               FROM usage WHERE provider = ? AND started > ?""",
            (provider, cutoff),
        ).fetchone()
        return {
            "requests": requests,
            "tokens": observed + estimated,
            "observedTokens": observed,
            "estimatedTokens": estimated,
            "unreportedRequests": unknown,
            "requestLimit": request_limit,
            "tokenLimit": token_limit,
        }, earliest

    def _windows(self, provider: str, limits: QuotaLimits, now: float):
        return (
            self._window(provider, now - MINUTE, limits.requests_per_minute, limits.tokens_per_minute),
            self._window(provider, now - DAY, limits.requests_per_day, limits.tokens_per_day),
        )

    @staticmethod
    def _over_limit(windows, now: float, estimate: int) -> tuple[bool, int | None]:
        blocking = [
            (earliest, duration)
            for (usage, earliest), duration in zip(windows, (MINUTE, DAY), strict=True)
            if usage["requests"] >= usage["requestLimit"] or usage["tokens"] + estimate > usage["tokenLimit"]
        ]
        if not blocking:
            return False, None
        # This is the first possible relief in every blocked rolling window.
        ends = [math.ceil(earliest + duration - now) for earliest, duration in blocking if earliest is not None]
        return True, max(ends, default=None)

    def status(self, provider: str, limits: QuotaLimits) -> dict:
        self._validate_provider(provider)
        now = self._clock()
        try:
            state, retry_after = self._circuit(provider).blocked(now)
            windows = self._windows(provider, limits, now)
        except sqlite3.Error:
            raise QuotaStorageError(_STORAGE_MESSAGE) from None
        if state is None:
            exceeded, retry_after = self._over_limit(windows, now, 1)
            if exceeded:
                state = "quota"
        return {
            "available": state is None,
            "state": state or "available",
            "retryAfter": retry_after,
            "minute": windows[0][0],
            "day": windows[1][0],
        }

    def reserve(self, provider: str, limits: QuotaLimits, estimated_tokens: int) -> Reservation:
        self._validate_provider(provider)
        if type(estimated_tokens) is not int or not 0 < estimated_tokens <= min(
            limits.tokens_per_minute, limits.tokens_per_day,
        ):
            raise QuotaDenied("quota", "La solicitud supera el presupuesto de tokens disponible.")
        now = self._clock()
        try:
            with self._db:
                self._db.execute("DELETE FROM usage WHERE started <= ?", (now - DAY,))
                state = self._circuit(provider)
                code, after = state.blocked(now)
                if code:
                    message = "El proveedor está en pausa por errores recientes." if code == "circuit_open" else "La cuota del proveedor está en pausa."
                    raise QuotaDenied(code, message, after)
                windows = self._windows(provider, limits, now)
                exceeded, after = self._over_limit(windows, now, estimated_tokens)
                if exceeded:
                    raise QuotaDenied("quota", "La cuota local del proveedor está agotada.", after)
                inserted = self._db.execute(
                    "INSERT INTO usage(provider, started, estimate) VALUES (?, ?, ?)",
                    (provider, now, estimated_tokens),
                )
                reservation = Reservation(provider, inserted.lastrowid)
                if state.failures >= self._failure_threshold:
                    self._save_circuit(provider, _Circuit(
                        state.quota_until, state.failures, now + self._probe_seconds, reservation.id,
                    ))
        except sqlite3.Error:
            raise QuotaStorageError(_STORAGE_MESSAGE) from None
        return reservation

    def finish(
        self, reservation: Reservation, actual_tokens: int | None = None,
        *, error_code: str | None = None, retry_after: float | None = None,
    ) -> None:
        if type(actual_tokens) is not int or not 0 <= actual_tokens <= 2**31 - 1:
            actual_tokens = None
        provider = reservation.provider
        now = self._clock()
        try:
            with self._db:
                result = self._db.execute(
                    "UPDATE usage SET actual=?, settled=1 WHERE provider=? AND id=? AND settled=0",
                    (actual_tokens, provider, reservation.id),
                )
                if result.rowcount == 1:
                    self._update_circuit(reservation, now, error_code, retry_after)
        except sqlite3.Error:
            raise QuotaStorageError(_STORAGE_MESSAGE) from None

    def _update_circuit(self, reservation, now, error_code, retry_after):
        state = self._circuit(reservation.provider)
        quota_until, failures, until, probe = (
            state.quota_until, state.failures, state.circuit_until, state.probe_id,
        )
        if error_code in {"quota", "busy"}:
            delay = retry_after
            if type(delay) not in {int, float} or not 0 < delay <= 2**31 - 1:
                delay = MINUTE
            quota_until = max(quota_until, now + delay)
        if failures < self._failure_threshold or probe == reservation.id:
            if error_code in _TRANSIENT:
                failures += 1
                if failures >= self._failure_threshold:
                    until = now + self._circuit_seconds
            elif error_code is None:
                failures, until = 0, 0
            elif probe == reservation.id:
                until = now + self._circuit_seconds
            probe = None
        updated = _Circuit(quota_until, failures, until, probe)
        if updated != state:
            self._save_circuit(reservation.provider, updated)
