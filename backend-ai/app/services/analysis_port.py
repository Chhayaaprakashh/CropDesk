"""The ONE hook where the analysis pipeline plugs in (vision + speech + LLM + grounding + escalation).

Implement `Analyzer.analyze` and pass it to create_app(analyzer=...). Until then the public and staff
submit routes answer 501. The analyzer must NOT save anything: the route saves the returned record and
the uploaded media, and handles idempotency (client_request_id).
"""
from __future__ import annotations

from typing import Protocol

from app.core.errors import AppError
from app.repositories.base import CaseRecord
from app.schemas.v1 import CaseAnalysisRequest


class Analyzer(Protocol):
    async def analyze(self, req: CaseAnalysisRequest, image: bytes, image_mime: str,
                      audio: bytes | None, audio_mime: str | None, correlation_id: str) -> CaseRecord: ...


class NotImplementedAnalyzer:
    async def analyze(self, *args, **kwargs) -> CaseRecord:
        raise AppError(501, "ANALYSIS_NOT_IMPLEMENTED", "The analysis service is not ready yet.")
