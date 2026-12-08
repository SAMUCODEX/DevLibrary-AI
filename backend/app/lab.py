"""Isolated Model Lab diagnostics with fixed prompts and no fallback."""
import json
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict

from .chat import ChatRequest
from .config import Profile
from .policy import CODER
from .remote_policy import ROUTES
from .router import Inference

COHORT = "v3-engine-diagnostic"
PROFILE = Profile(4096, 384, 0.2, 600)


class LabRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    caseId: str
    modelId: str
    allowRemote: bool = False


class Laboratory:
    def __init__(self, root):
        cohort = json.loads((root / "docs/test-cases.json").read_text(encoding="utf-8"))
        self.cases = {case["id"]: case for case in cohort["cases"]}
        self.source = cohort["id"]
        markdown = (root / "docs/system-prompt.md").read_text(encoding="utf-8")
        self.prompt = markdown.split(chr(96) * 3)[1].split("\n", 1)[1].rstrip("\n")

    def catalog(self, models):
        return {
            "cohort": COHORT, "caseSource": self.source, "origin": "provisional",
            "system": self.prompt,
            "cases": [{"id": row["id"], "title": row["title"], "criteria": row["criteria"]}
                      for row in self.cases.values()],
            "models": [model for model in models if model["available"] and not model.get("experimental")],
        }

    def prepare(self, request):
        if request.caseId not in self.cases or request.modelId not in {"coder", *ROUTES}:
            raise ValueError("Caso o candidato de diagnóstico desconocido")
        case = self.cases[request.caseId]
        chat = ChatRequest(message=case["prompt"], mode="manual", modelId=request.modelId,
                           allowRemote=request.allowRemote)
        route = ROUTES.get(request.modelId)
        messages = [{"role": "system", "content": self.prompt}, {"role": "user", "content": case["prompt"]}]
        plan = Inference(route.model if route else CODER, "BALANCED", PROFILE, messages, [], route)
        record = {
            "cohort": COHORT, "caseSource": self.source, "origin": "provisional",
            "caseId": case["id"], "case": case["prompt"], "criteria": case["criteria"],
            "system": self.prompt, "modelId": request.modelId, "reviewStatus": "pending_review",
            "executedAt": datetime.now(timezone.utc).isoformat(),
            "configuration": {"contextTokens": PROFILE.num_ctx, "maxOutputTokens": PROFILE.num_predict,
                              "temperature": PROFILE.temperature, "fallback": False, "rag": False},
        }
        return chat, plan, record
