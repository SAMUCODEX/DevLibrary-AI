"""Deterministic routing. A request may change routes only before visible output."""
from contextlib import aclosing
from dataclasses import dataclass

from .chat import prepare_messages
from .config import Profile
from .ollama import ProviderError
from .policy import CODER, EXPERIMENTAL, OLLAMA
from .remote_policy import ROUTES, RemoteRoute

LOCAL_ERRORS = {"busy", "unavailable", "resident_model", "timeout"}
REMOTE_ERRORS = {"quota", "busy", "unavailable", "timeout", "upstream"}


@dataclass(frozen=True)
class Inference:
    model: str
    profile_name: str
    profile: Profile
    messages: list[dict[str, str]]
    sources: list[list[str]]
    remote: RemoteRoute | None = None

    @property
    def provider(self):
        return self.remote.provider if self.remote else OLLAMA


def prepare(request, settings, excerpts):
    profile_name = request.profile_name
    profile = settings.profiles[profile_name]
    try:
        messages, sources = prepare_messages(request, profile, excerpts)
    except ValueError:
        if request.mode != "auto" or request.profile or profile_name != "ECO":
            raise
        profile_name, profile = "BALANCED", settings.balanced
        messages, sources = prepare_messages(request, profile, excerpts)
    return Inference(request.model, profile_name, profile, messages, sources, ROUTES.get(request.modelId))


async def infer(ollama, remote, request, primary, request_id, *, allow_fallback=True):
    plan = primary
    fallback_reason = None
    while True:
        meta = {
            "requestId": request_id, "mode": request.mode, "provider": plan.provider,
            "model": plan.model, "profile": plan.profile_name,
            "experimental": plan.model == EXPERIMENTAL,
        }
        if fallback_reason:
            meta["fallback"] = fallback_reason
        yield "meta", meta
        visible = False
        if plan.remote:
            provider_stream = remote.stream(plan.remote, plan.profile_name, plan.profile, plan.messages)
        else:
            provider_stream = ollama.stream(plan.model, plan.profile_name, plan.profile, plan.messages)
        try:
            async with aclosing(provider_stream) as stream:
                async for kind, payload in stream:
                    visible |= kind == "delta"
                    if kind == "done":
                        payload = {**payload, "sources": [], "contextSources": (
                            [] if plan.model == EXPERIMENTAL else plan.sources
                        )}
                    yield kind, payload
            return
        except ProviderError as error:
            if visible or fallback_reason or not allow_fallback:
                raise
            if plan.remote and request.fallbackLocal and error.code in REMOTE_ERRORS:
                plan = Inference(CODER, plan.profile_name, plan.profile, plan.messages, plan.sources)
            elif (not plan.remote and request.mode == "auto" and request.allowRemote
                  and error.code in LOCAL_ERRORS and (candidate := remote.ready())):
                plan = Inference(candidate.model, plan.profile_name, plan.profile,
                                 plan.messages, plan.sources, candidate)
            else:
                raise
            fallback_reason = error.code
