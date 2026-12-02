import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.staff_auth import StaffAuth, StaffUser
from app.main import create_app
from app.repositories.base import InMemoryCaseRepository
from app.schemas.enums import CaseStatus, Role
from app.services.media_store import InMemoryMediaStore
from tests.conftest import CID, make_record

SECRET = "x" * 32
OTHER = "case_aaaaaaaaaaaa"


def make_auth(clock=None):
    kw = {"clock": clock} if clock else {}
    return StaffAuth(SECRET, [StaffUser("officer", "pw-officer", Role.EXTENSION_OFFICER)], **kw)


@pytest.fixture
def env():
    repo, media = InMemoryCaseRepository(), InMemoryMediaStore()
    repo.save(make_record())
    repo.save(make_record(status=CaseStatus.ESCALATED, escalation=True, case_id=OTHER))
    media.save(CID, "image", b"\xff\xd8\xffJPEG", "image/jpeg")
    media.save(CID, "audio", b"RIFFWAVE", "audio/wav")
    app = create_app(Settings(), repo, staff_auth=make_auth(), media=media)
    return TestClient(app), repo


def token(c, user="officer", pw="pw-officer"):
    r = c.post("/api/v1/auth/login", json={"username": user, "password": pw})
    return r


def auth(c):
    return {"Authorization": "Bearer " + token(c).json()["access_token"]}


def test_login_ok_and_token_works(env):
    c, _ = env
    r = token(c)
    assert r.status_code == 200 and r.json()["role"] == "extension_officer" and r.json()["token_type"] == "bearer"
    assert c.get(f"/api/v1/cases/{CID}", headers=auth(c)).status_code == 200


def test_wrong_password_and_throttle(env):
    c, _ = env
    for _ in range(5):
        assert token(c, pw="nope").status_code == 401
    assert token(c, pw="nope").status_code == 429
    assert token(c).status_code == 429  # even the right password waits out the lockout


def test_login_disabled_when_not_configured():
    c = TestClient(create_app(Settings(), staff_auth=StaffAuth("", [])))
    assert c.post("/api/v1/auth/login", json={"username": "a", "password": "b"}).status_code == 503
    assert c.get("/api/v1/cases").status_code == 401


def test_tampered_and_expired_tokens_rejected():
    now = [1000.0]
    a = make_auth(clock=lambda: now[0])
    c = TestClient(create_app(Settings(), InMemoryCaseRepository(), staff_auth=a))
    tok = c.post("/api/v1/auth/login", json={"username": "officer", "password": "pw-officer"}).json()["access_token"]
    assert c.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    body, sig = tok.split(".")
    for bad in (f"{body}.{sig[:-2]}AA", f"{body}x.{sig}", "garbage"):
        assert c.get("/api/v1/cases", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    now[0] += 9 * 3600
    assert c.get("/api/v1/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_list_requires_auth_and_filters(env):
    c, _ = env
    assert c.get("/api/v1/cases").status_code == 401
    ids = [x["case_id"] for x in c.get("/api/v1/cases", headers=auth(c)).json()]
    assert set(ids) == {CID, OTHER}
    only = c.get("/api/v1/cases?status=ESCALATED", headers=auth(c)).json()
    assert [x["case_id"] for x in only] == [OTHER]


def test_media_staff_only_and_safe(env):
    c, _ = env
    assert c.get(f"/api/v1/cases/{CID}/image").status_code == 401
    r = c.get(f"/api/v1/cases/{CID}/image", headers=auth(c))
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content.startswith(b"\xff\xd8\xff")
    assert r.headers["cache-control"] == "private, no-store" and r.headers["x-content-type-options"] == "nosniff"
    assert c.get(f"/api/v1/cases/{CID}/audio", headers=auth(c)).content == b"RIFFWAVE"
    assert c.get(f"/api/v1/cases/{OTHER}/image", headers=auth(c)).status_code == 404
    assert c.get("/api/v1/cases/..%2F..%2Fetc/image", headers=auth(c)).status_code == 404
    assert c.get("/api/v1/cases/not-a-case-id/image", headers=auth(c)).status_code == 404
