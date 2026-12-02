"""Staff-only reads the review screen needs: case list and the uploaded photo / voice note."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core.auth import Principal, require_roles
from app.core.errors import AppError
from app.schemas.enums import CaseStatus, Role
from app.schemas.v1 import CaseAnalysisResponse, ErrorResponse
from app.services.media_store import CASE_ID_RE

router = APIRouter(prefix="/api/v1")
ANY_STAFF = require_roles(Role.EXTENSION_OFFICER, Role.EXPERT, Role.SERVICE)
ERR = {c: {"model": ErrorResponse} for c in (401, 403, 404)}
SAFE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


@router.get("/cases", response_model=list[CaseAnalysisResponse], responses=ERR)
def list_cases(request: Request, status: CaseStatus | None = None, limit: int = Query(200, ge=1, le=500),
               _: Principal = Depends(ANY_STAFF)):
    items = [r.analysis for r in request.app.state.repo.list_all() if status is None or r.analysis.status == status]
    items.sort(key=lambda a: a.created_at, reverse=True)
    return items[:limit]


def _serve(request: Request, case_id: str, kind: str) -> Response:
    if not CASE_ID_RE.match(case_id):
        raise AppError(404, "CASE_NOT_FOUND", "Case not found.")
    hit = request.app.state.media.load(case_id, kind)
    if hit is None:
        raise AppError(404, "MEDIA_NOT_FOUND", f"No {kind} stored for this case.")
    return Response(content=hit[0], media_type=hit[1], headers=SAFE_HEADERS)


@router.get("/cases/{case_id}/image", responses=ERR)
def case_image(case_id: str, request: Request, _: Principal = Depends(ANY_STAFF)):
    return _serve(request, case_id, "image")


@router.get("/cases/{case_id}/audio", responses=ERR)
def case_audio(case_id: str, request: Request, _: Principal = Depends(ANY_STAFF)):
    return _serve(request, case_id, "audio")
