"""The one path for every model call.

- every output is validated against a pydantic schema (the real client does this);
- bad output is retried exactly once, with a short reminder added to the system prompt;
- anything else that fails is NOT retried here (the client already retries network errors);
- failures become ModelFailure carrying the escalation code, with a safe message;
- every attempt is written to the usage log (tokens, latency, model, stage).
Prompts, user text and model output are never logged or put in error messages.
"""
from __future__ import annotations

import time
from typing import Any

from app.nexus.client import NexusAudio, NexusError, NexusResult
from app.schemas.enums import EscalationCode
from app.services.usage_log import UsageLog

RETRY_HINT = ("\n\nYour previous reply was not valid. Reply with ONLY one JSON object that matches "
              "the required schema, and no other text.")


class ModelFailure(Exception):
    """A model call failed for good. The caller turns this into an escalation, never a guess."""

    def __init__(self, stage: str, escalation_code: EscalationCode, nexus_code: str):
        self.stage, self.escalation_code, self.nexus_code = stage, escalation_code, nexus_code
        super().__init__(f"Model call failed at stage '{stage}' ({nexus_code}).")


def _escalation_for(nexus_code: str) -> EscalationCode:
    if nexus_code == "INVALID_MODEL_OUTPUT":
        return EscalationCode.INVALID_MODEL_OUTPUT
    if nexus_code == "NEXUS_UNSUPPORTED_LANGUAGE":
        return EscalationCode.UNSUPPORTED_LANGUAGE
    return EscalationCode.MODEL_FAILURE


class ModelRunner:
    def __init__(self, client: Any, usage: UsageLog | None = None):
        self.client = client
        self.usage = usage or UsageLog()

    async def _run(self, *, stage: str, method: str, model: str | None, case_id: str | None,
                   correlation_id: str | None, call, system: str | None = None):
        attempts = 2 if system is not None else 1  # only prompt-based calls can be retried with a hint
        for attempt in range(1, attempts + 1):
            prompt = system if (attempt == 1 or system is None) else system + RETRY_HINT
            t0 = time.perf_counter()
            base = dict(case_id=case_id, correlation_id=correlation_id, stage=stage, method=method, attempt=attempt)
            try:
                res = await call(prompt)
            except NexusError as e:
                code = getattr(e, "code", "NEXUS_UPSTREAM")
                self.usage.record(**base, model=model or "", input_tokens=0, output_tokens=0,
                                  latency_ms=int((time.perf_counter() - t0) * 1000), success=False, error_code=code)
                if code == "INVALID_MODEL_OUTPUT" and attempt < attempts:
                    continue
                raise ModelFailure(stage, _escalation_for(code), code) from None
            if isinstance(res, NexusAudio):
                self.usage.record(**base, model=res.model, input_tokens=0, output_tokens=0,
                                  latency_ms=res.latency_ms, success=True, input_chars=res.input_chars)
            else:
                self.usage.record(**base, model=res.model, input_tokens=res.input_tokens,
                                  output_tokens=res.output_tokens, latency_ms=res.latency_ms, success=True)
            return res

    async def json(self, stage: str, system: str, user: str, schema_model: Any, *, model: str | None = None,
                   case_id: str | None = None, correlation_id: str | None = None, max_tokens: int = 700) -> NexusResult:
        return await self._run(
            stage=stage, method="complete_json", model=model, case_id=case_id, correlation_id=correlation_id,
            system=system, call=lambda s: self.client.complete_json(s, user, schema_model, model=model, max_tokens=max_tokens))

    async def image(self, stage: str, image_bytes: bytes, mime: str, system: str, user: str, schema_model: Any, *,
                    model: str | None = None, case_id: str | None = None, correlation_id: str | None = None,
                    max_tokens: int = 700) -> NexusResult:
        return await self._run(
            stage=stage, method="analyze_image", model=model, case_id=case_id, correlation_id=correlation_id,
            system=system, call=lambda s: self.client.analyze_image(image_bytes, mime, s, user, schema_model,
                                                                    model=model, max_tokens=max_tokens))

    async def transcribe(self, stage: str, audio_bytes: bytes, mime: str, *, language_hint: str | None = None,
                         case_id: str | None = None, correlation_id: str | None = None) -> NexusResult:
        return await self._run(
            stage=stage, method="transcribe", model=None, case_id=case_id, correlation_id=correlation_id,
            call=lambda _s: self.client.transcribe(audio_bytes, mime, language_hint=language_hint))

    async def speech(self, stage: str, text: str, language: str | None = None, *, case_id: str | None = None,
                     correlation_id: str | None = None) -> NexusAudio:
        return await self._run(
            stage=stage, method="synthesize", model=None, case_id=case_id, correlation_id=correlation_id,
            call=lambda _s: self.client.synthesize(text, language))