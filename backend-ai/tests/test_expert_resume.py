import pytest
from fastapi.testclient import TestClient

from app.api.expert import router as expert_router
from app.core.config import Settings
from app.main import create_app
from app.schemas.enums import CaseStatus, ReviewStatus
from tests.conftest import CID, EXPERT, OFFICER, TestOnlyHeaderAuth, make_record

URL = f"/api/v1/cases/{CID}/resume-review"
NOTE = {"note": "Expert checked photo and weather notes."}


@pytest.fixture
def escalated_repo(repo):
    repo.save(make_record(status=CaseStatus.ESCALATED, escalation=True))
    return repo


@pytest.fixture
def ex_client(escalated_repo):
    app = create_app(Settings(), escalated_repo, TestOnlyHeaderAuth())
    app.include_router(expert_router)  # main.py will include it for real
    return TestClient(app)


def test_expert_can_resume_escalated_case(ex_client, escalated_repo):
    assert ex_client.post(URL, json=NOTE, headers=EXPERT).status_code == 204
    rec = escalated_repo.get(CID)
    assert rec.analysis.status == CaseStatus.PENDING_REVIEW
    assert rec.analysis.escalation_required is False
    assert rec.analysis.review_status == ReviewStatus.PENDING
    assert [e.action for e in rec.audit] == ["expert_resume_review", "escalation_cleared"]
    assert rec.audit[0].actor_id == "expert-1" and rec.audit[0].detail == NOTE["note"]


def test_officer_cannot_resume(ex_client, escalated_repo):
    assert ex_client.post(URL, json=NOTE, headers=OFFICER).status_code == 403
    assert escalated_repo.get(CID).analysis.status == CaseStatus.ESCALATED


def test_anonymous_cannot_resume(ex_client):
    assert ex_client.post(URL, json=NOTE).status_code == 401


@pytest.mark.parametrize("body", [{}, {"note": "ok"}, {"note": "fine note", "reviewer_id": "me"}])
def test_resume_needs_a_real_note_and_rejects_extra_fields(ex_client, body):
    assert ex_client.post(URL, json=body, headers=EXPERT).status_code == 422


def test_only_escalated_cases_can_be_resumed(ex_client, escalated_repo):
    escalated_repo.save(make_record())  # PENDING_REVIEW
    r = ex_client.post(URL, json=NOTE, headers=EXPERT)
    assert r.status_code == 409 and r.json()["code"] == "INVALID_TRANSITION"


def test_cannot_resume_a_case_with_no_advisory(ex_client, escalated_repo):
    rec = make_record(status=CaseStatus.ESCALATED, escalation=True)
    rec.advisory_versions, rec.analysis.proposed_advisory = [], None
    escalated_repo.save(rec)
    r = ex_client.post(URL, json=NOTE, headers=EXPERT)
    assert r.status_code == 409 and r.json()["code"] == "NO_ADVISORY"
    assert escalated_repo.get(CID).analysis.status == CaseStatus.ESCALATED


def test_unknown_case_is_404(ex_client):
    r = ex_client.post("/api/v1/cases/case_ffffffffffff/resume-review", json=NOTE, headers=EXPERT)
    assert r.status_code == 404


def test_officer_can_approve_after_expert_resume(ex_client):
    assert ex_client.post(URL, json=NOTE, headers=EXPERT).status_code == 204
    r = ex_client.post(f"/api/v1/cases/{CID}/approve", json={"advisory_version": 1}, headers=OFFICER)
    assert r.status_code == 200 and r.json()["reviewer_id"] == "officer-1"


def test_expert_cannot_approve_directly(ex_client):
    ex_client.post(URL, json=NOTE, headers=EXPERT)
    assert ex_client.post(f"/api/v1/cases/{CID}/approve", json={"advisory_version": 1}, headers=EXPERT).status_code == 403
