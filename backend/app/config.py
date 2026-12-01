"""Validated, server-owned inference settings."""
from dataclasses import dataclass
import ipaddress
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Profile:
    num_ctx: int
    num_predict: int
    temperature: float
    keep_alive: int

    def __post_init__(self):
        if not 512 <= self.num_ctx <= 16384:
            raise ValueError("NUM_CTX debe estar entre 512 y 16384")
        if not 32 <= self.num_predict <= min(4096, self.num_ctx - 256):
            raise ValueError("NUM_PREDICT debe dejar al menos 256 tokens para la entrada")
        if not 0 <= self.temperature <= 2 or not 0 <= self.keep_alive <= 3600:
            raise ValueError("TEMPERATURE o KEEP_ALIVE fuera de rango")


@dataclass(frozen=True)
class Settings:
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_exclusive: bool = False
    queue_size: int = 1
    queue_timeout: float = 10
    request_timeout: float = 120
    requests_per_minute: int = 30
    eco: Profile = Profile(2048, 256, 0.2, 600)
    balanced: Profile = Profile(4096, 768, 0.3, 600)
    deep: Profile = Profile(4096, 384, 0.2, 0)

    @property
    def profiles(self):
        return {"ECO": self.eco, "BALANCED": self.balanced, "DEEP": self.deep}

    def __post_init__(self):
        url = urlsplit(self.ollama_url)
        try:
            is_loopback = ipaddress.ip_address(url.hostname or "").is_loopback
            valid_port = url.port is not None and url.port > 0
        except ValueError:
            is_loopback = valid_port = False
        if (url.scheme != "http" or not is_loopback or not valid_port or "%" in url.netloc
                or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("DEVLIB_OLLAMA_URL requiere una IP de loopback HTTP y un puerto")
        if not 0 <= self.queue_size <= 8 or not 0.1 <= self.queue_timeout <= 60:
            raise ValueError("Tamaño o tiempo de espera de la cola fuera de rango")
        if not 1 <= self.request_timeout <= 600 or not 1 <= self.requests_per_minute <= 300:
            raise ValueError("Tiempo de solicitud o frecuencia fuera de rango")

    @classmethod
    def from_env(cls):
        def get(name, cast, default):
            value = os.environ.get("DEVLIB_" + name)
            if value is None:
                return default
            try:
                return cast(value)
            except ValueError:
                raise ValueError("Valor inválido en DEVLIB_" + name) from None

        def enabled(value):
            if value not in {"0", "1"}:
                raise ValueError
            return value == "1"

        def profile(name, default):
            return Profile(
                get(name + "_NUM_CTX", int, default.num_ctx),
                get(name + "_NUM_PREDICT", int, default.num_predict),
                get(name + "_TEMPERATURE", float, default.temperature),
                get(name + "_KEEP_ALIVE", int, default.keep_alive),
            )

        return cls(
            ollama_url=get("OLLAMA_URL", str, cls.ollama_url),
            ollama_exclusive=get("OLLAMA_EXCLUSIVE", enabled, cls.ollama_exclusive),
            queue_size=get("QUEUE_SIZE", int, cls.queue_size),
            queue_timeout=get("QUEUE_TIMEOUT", float, cls.queue_timeout),
            request_timeout=get("REQUEST_TIMEOUT", float, cls.request_timeout),
            requests_per_minute=get("REQUESTS_PER_MINUTE", int, cls.requests_per_minute),
            eco=profile("ECO", cls.eco),
            balanced=profile("BALANCED", cls.balanced),
            deep=profile("DEEP", cls.deep),
        )
