"""Farmer-facing routes. No staff login; everything is narrow and rate limited.

Farmers can: submit a report, see the status of their own case (by its unguessable id), and get the
APPROVED advisory as text and audio. They can never see analysis details, reviewer ids or notes.
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import ValidationError

from app.core.errors import AppError
from app.schemas.enums import CaseStatus
from app.schemas.v1 import AudioGenerationResponse, CaseAnalysisRequest, ErrorResponse, Strict
from app.services import uploads
from app.services.audio_service import generate_advisory_audio
from app.services.media_store import CASE_ID_RE
from app.services.review_service import ReviewService

router = APIRouter(prefix="/api/v1/public")
ERR = {c: {"model": ErrorResponse} for c in (404, 409, 413, 415, 422, 429, 501)}
SAFE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


class PublicAdvisory(Strict):
    version: int
    text: str
    language: str
    safety_instructions: list[str]


class PublicCaseStatus(Strict):
    case_id: str
    status: CaseStatus
    language: str | None = None
    advisory: PublicAdvisory | None = None
    needs_from_farmer: str | None = None


class PublicSubmitResponse(Strict):
    case_id: str
    status: CaseStatus


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _valid(case_id: str) -> None:
    if not CASE_ID_RE.match(case_id):
        raise AppError(404, "CASE_NOT_FOUND", "Case not found.")


def _limit(request: Request, name: str) -> None:
    if not request.app.state.limiters[name].hit(_ip(request)):
        raise AppError(429, "RATE_LIMITED", "Too many requests. Please try again later.")


@router.post("/cases", response_model=PublicSubmitResponse, responses=ERR)
async def submit(request: Request, payload: str = Form(...), image: UploadFile = File(...),
                 audio: UploadFile | None = File(None)):
    s = request.app.state.settings
    _limit(request, "submit")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > s.max_image_bytes + s.max_audio_bytes + 1024 * 1024:
        raise AppError(413, "FILE_TOO_LARGE", "Upload is too large.")
    try:
        req = CaseAnalysisRequest.model_validate_json(payload)
    except ValidationError as e:
        raise AppError(422, "VALIDATION_ERROR", "payload is not a valid report.",
                       [{"loc": [str(x) for x in d["loc"]], "msg": d["msg"]} for d in e.errors()])
    img = await image.read()
    img_mime = uploads.validate_image(img, s.max_image_bytes)
    aud, aud_mime = None, None
    if audio is not None:
        aud = await audio.read()
        aud_mime = uploads.validate_audio(aud, audio.content_type, s.max_audio_bytes)

    repo = request.app.state.repo
    existing = repo.find_by_client_request_id(req.client_request_id)  # idempotent retry
    if existing is not None:
        return PublicSubmitResponse(case_id=existing.analysis.case_id, status=existing.analysis.status)

    record = await request.app.state.analyzer.analyze(req, img, img_mime, aud, aud_mime, request.state.correlation_id)
    record.client_request_id = req.client_request_id
    repo.save(record)
    media, cid = request.app.state.media, record.analysis.case_id
    media.save(cid, "image", img, img_mime)
    if aud is not None:
        media.save(cid, "audio", aud, aud_mime or "application/octet-stream")
    return PublicSubmitResponse(case_id=cid, status=record.analysis.status)


@router.get("/cases/{case_id}/status", response_model=PublicCaseStatus, responses=ERR)
def case_status(case_id: str, request: Request):
    _valid(case_id)
    rec = request.app.state.repo.get(case_id)
    if rec is None:
        raise AppError(404, "CASE_NOT_FOUND", "Case not found.")
    a = rec.analysis
    adv = None
    if a.status == CaseStatus.APPROVED and rec.approved is not None:
        x = rec.approved.advisory
        adv = PublicAdvisory(version=x.version, text=x.text, language=x.language, safety_instructions=x.safety_instructions)
    needs = None
    if a.status == CaseStatus.ESCALATED:
        needs = next((r.needs_from_farmer for r in a.escalation_reasons if r.needs_from_farmer), None)
    return PublicCaseStatus(case_id=case_id, status=a.status, language=adv.language if adv else a.farm.farmer_language,
                            advisory=adv, needs_from_farmer=needs)


@router.post("/cases/{case_id}/advisory-audio", response_model=AudioGenerationResponse, responses=ERR)
async def advisory_audio(case_id: str, request: Request):
    _valid(case_id)
    _limit(request, "audio")
    approved = ReviewService(request.app.state.repo).farmer_advisory(case_id)  # 404 / 409 unless APPROVED
    return await generate_advisory_audio(case_id, approved, request.app.state.nexus,
                                         request.app.state.media, request.app.state.settings)


@router.get("/cases/{case_id}/advisory-audio/file", responses=ERR)
def advisory_audio_file(case_id: str, request: Request, v: int = Query(..., ge=1, le=9999)):
    _valid(case_id)
    approved = ReviewService(request.app.state.repo).farmer_advisory(case_id)
    hit = request.app.state.media.load(case_id, f"advisory_audio_v{v}") if v == approved.advisory.version else None
    if hit is None:
        raise AppError(404, "AUDIO_NOT_FOUND", "No audio for this advisory.")
    return Response(content=hit[0], media_type=hit[1], headers=SAFE_HEADERS)
