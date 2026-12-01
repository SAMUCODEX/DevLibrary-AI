"""Model Router allowlist and strict provider cost policy."""
import re
from types import MappingProxyType

ZERO_COST = "ZERO_COST"
OLLAMA = "ollama"
REMOTE_PROVIDERS = MappingProxyType({
    "gemini": "Google Gemini",
    "groq": "Groq",
    "openrouter": "OpenRouter",
})
AUTHORIZED_PROVIDERS = (OLLAMA, *REMOTE_PROVIDERS)

DEFAULT_MODEL_ID = "coder"
CODER = "qwen2.5-coder:3b"
EXPERIMENTAL = "qwen3:4b"
MODELS = MappingProxyType({DEFAULT_MODEL_ID: CODER, "qwen3": EXPERIMENTAL})
PROFILE_MODEL = MappingProxyType({"ECO": CODER, "BALANCED": CODER, "DEEP": EXPERIMENTAL})

# Full local manifest digests with prefixes confirmed in the official catalog.
OLLAMA_DIGESTS = MappingProxyType({
    CODER: "f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225",
    EXPERIMENTAL: "359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7",
})
DIGEST = re.compile(r"(?:sha256:)?([0-9a-f]{64})", re.IGNORECASE)


def normalize_digest(value: object) -> str | None:
    match = DIGEST.fullmatch(value) if isinstance(value, str) else None
    return match[1].lower() if match else None


def ollama_name(record: dict) -> str | None:
    model, name = record.get("model"), record.get("name")
    if model and name and model != name:
        return None
    value = model or name
    return value if isinstance(value, str) and value else None


def is_ollama_remote(record: dict) -> bool:
    return bool(record.get("remote_model") or record.get("remote_host"))


def approved_ollama_tags(records: list[dict]) -> dict[str, str]:
    approved = {}
    seen = set()
    for record in records:
        name = ollama_name(record)
        if name not in OLLAMA_DIGESTS:
            continue
        if name in seen:
            approved.pop(name, None)
        elif normalize_digest(record.get("digest")) == OLLAMA_DIGESTS[name] and not is_ollama_remote(record):
            approved[name] = OLLAMA_DIGESTS[name]
        seen.add(name)
    return approved
