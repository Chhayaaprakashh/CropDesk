"""Expert-only routes. Kept in its own router so the shared route list in v1.py is untouched."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.core.auth import Principal, require_roles
from app.schemas.enums import Role
from app.schemas.v1 import ErrorResponse, ResumeReviewRequest
from app.services.review_service import ReviewService

router = APIRouter(prefix="/api/v1")
EXPERT = require_roles(Role.EXPERT)
ERR = {c: {"model": ErrorResponse} for c in (401, 403, 404, 409, 422)}


@router.post("/cases/{case_id}/resume-review", status_code=204, responses=ERR)
def resume_review(case_id: str, body: ResumeReviewRequest, request: Request,
                  who: Principal = Depends(EXPERT)):
    ReviewService(request.app.state.repo).resume_review(case_id, body, who, request.state.correlation_id)
