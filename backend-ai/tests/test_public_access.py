import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.nexus.client import NexusAudio, NexusError
from app.repositories.base import InMemoryCaseRepository
from app.schemas.enums import CaseStatus, EscalationCode
from app.schemas.v1 import ApprovedAdvisory, EscalationReason
from app.services.analysis_port import NotImplementedAnalyzer
from app.services.media_store import InMemoryMediaStore
from tests.conftest import CID, make_record

JPEG = b"\xff\xd8\xff" + b"0" * 50
TTS_SETTINGS = Settings(nexus_base_url="https://n.test/v1", nexus_api_key="k", nexus_tts_model="polly-standard")


def payload(rid="req-000000001"):
    return '{"farm": {"farmer_id": "f_1", "crop": "tomato", "farmer_language": "hi"}, "client_request_id": "%s"}' % rid


class FakeAnalyzer:
    def __init__(self):
        self.calls = 0

    async def analyze(self, req, image, image_mime, audio, audio_mime, correlation_id):
        self.calls += 1
        return make_record(case_id="case_" + uuid.uuid4().hex[:12])


class FakeNexus:
    def __init__(self, error=None):
        self.calls, self.error, self.last_text = 0, error, None

    async def synthesize(self, text, language=None, voice=None):
        self.calls += 1
        self.last_text = text
        if self.error:
            raise self.error
        return NexusAudio(audio=b"ID3audio", mime="audio/mpeg", model="polly-standard")


def build(settings=Settings(), nexus=None, analyzer=None):
    repo, media = InMemoryCaseRepository(), InMemoryMediaStore()
    app = create_app(settings, repo, analyzer=analyzer, media=media, nexus=nexus)
    return TestClient(app), repo, media


def post_case(c, rid="req-000000001", image=JPEG, audio=None):
    files = {"image": ("leaf.jpg", image, "image/jpeg")}
    if audio:
        files["audio"] = ("v.webm", audio, "audio/webm")
    return c.post("/api/v1/public/cases", data={"payload": payload(rid)}, files=files)


def approve(repo, lang="hi"):
    rec = make_record(status=CaseStatus.APPROVED)
    adv = rec.analysis.proposed_advisory.model_copy(update={"language": lang, "safety_instructions": ["Wear gloves."]})
    rec.analysis.proposed_advisory = adv
    rec.advisory_versions = [adv]
    rec.approved = ApprovedAdvisory(case_id=CID, advisory=adv, reviewer_id="officer-1",
                                    approved_at=datetime(2026, 12, 1, tzinfo=timezone.utc), review_notes="internal note")
    repo.save(rec)


def test_submit_501_until_pipeline_is_plugged_in():
    c, _, _ = build(analyzer=NotImplementedAnalyzer())  # explicit: do not depend on ANALYZER in the developer's .env
    r = post_case(c)
    assert r.status_code == 501 and r.json()["code"] == "ANALYSIS_NOT_IMPLEMENTED"


def test_submit_saves_case_and_media_and_is_idempotent():
    an = FakeAnalyzer()
    c, repo, media = build(analyzer=an)
    r = post_case(c, audio=b"abc")
    assert r.status_code == 200
    cid = r.json()["case_id"]
    assert repo.get(cid).client_request_id == "req-000000001"
    assert media.load(cid, "image")[1] == "image/jpeg" and media.load(cid, "audio")[1] == "audio/webm"
    again = post_case(c)
    assert again.json()["case_id"] == cid and an.calls == 1


def test_submit_validation():
    c, _, _ = build(analyzer=FakeAnalyzer())
    assert post_case(c, image=b"not an image").status_code == 415
    assert c.post("/api/v1/public/cases", data={"payload": "{}"}, files={"image": ("a.jpg", JPEG, "image/jpeg")}).status_code == 422
    bad_audio = c.post("/api/v1/public/cases", data={"payload": payload("req-000000002")},
                       files={"image": ("a.jpg", JPEG, "image/jpeg"), "audio": ("a.txt", b"x", "text/plain")})
    assert bad_audio.status_code == 415


def test_submit_rate_limited(monkeypatch):
    monkeypatch.setenv("PUBLIC_SUBMIT_LIMIT_PER_HOUR", "2")
    c, _, _ = build(analyzer=FakeAnalyzer())
    codes = [post_case(c, rid=f"req-00000000{i}").status_code for i in range(3)]
    assert codes == [200, 200, 429]


def test_status_hides_everything_until_approved():
    c, repo, _ = build()
    repo.save(make_record())
    body = c.get(f"/api/v1/public/cases/{CID}/status").json()
    assert body["status"] == "PENDING_REVIEW" and body["advisory"] is None
    assert set(body) == {"case_id", "status", "language", "advisory", "needs_from_farmer"}


def test_status_approved_shows_text_but_no_reviewer_data():
    c, repo, _ = build()
    approve(repo)
    r = c.get(f"/api/v1/public/cases/{CID}/status")
    adv = r.json()["advisory"]
    assert adv["text"] and adv["safety_instructions"] == ["Wear gloves."] and adv["language"] == "hi"
    assert "reviewer" not in r.text and "internal note" not in r.text and "citations" not in r.text


def test_status_escalated_tells_farmer_what_to_send():
    c, repo, _ = build()
    rec = make_record(status=CaseStatus.ESCALATED, escalation=True)
    rec.analysis.escalation_reasons = [EscalationReason(code=EscalationCode.IMAGE_UNUSABLE, message="blurry",
                                                       needs_from_farmer="A clear close photo")]
    repo.save(rec)
    body = c.get(f"/api/v1/public/cases/{CID}/status").json()
    assert body["needs_from_farmer"] == "A clear close photo" and body["advisory"] is None


def test_status_unknown_or_malformed_id_is_404():
    c, _, _ = build()
    assert c.get("/api/v1/public/cases/case_aaaaaaaaaaaa/status").status_code == 404
    assert c.get("/api/v1/public/cases/whatever/status").status_code == 404


def test_audio_needs_approval():
    nx = FakeNexus()
    c, repo, _ = build(TTS_SETTINGS, nx)
    repo.save(make_record())
    assert c.post(f"/api/v1/public/cases/{CID}/advisory-audio").status_code == 409
    assert c.get(f"/api/v1/public/cases/{CID}/advisory-audio/file?v=1").status_code == 409
    assert nx.calls == 0


def test_audio_generated_cached_served_and_includes_safety_text():
    nx = FakeNexus()
    c, repo, _ = build(TTS_SETTINGS, nx)
    approve(repo)
    r = c.post(f"/api/v1/public/cases/{CID}/advisory-audio").json()
    assert r["status"] == "GENERATED" and r["audio_ref"].endswith("advisory-audio/file?v=1")
    assert "Wear gloves." in nx.last_text
    c.post(f"/api/v1/public/cases/{CID}/advisory-audio")
    assert nx.calls == 1  # second call is served from the cache: no extra Nexus tokens
    f = c.get(r["audio_ref"])
    assert f.status_code == 200 and f.content == b"ID3audio" and f.headers["content-type"] == "audio/mpeg"
    assert c.get(f"/api/v1/public/cases/{CID}/advisory-audio/file?v=2").status_code == 404


def test_audio_unsupported_language_not_configured_and_failure():
    c, repo, _ = build(TTS_SETTINGS, FakeNexus(NexusError("NEXUS_UNSUPPORTED_LANGUAGE", "no kn voice")))
    approve(repo, lang="kn")
    assert c.post(f"/api/v1/public/cases/{CID}/advisory-audio").json()["status"] == "UNSUPPORTED_LANGUAGE"

    c, repo, _ = build(Settings(), FakeNexus())
    approve(repo)
    assert c.post(f"/api/v1/public/cases/{CID}/advisory-audio").json()["status"] == "NOT_CONFIGURED"

    c, repo, _ = build(TTS_SETTINGS, FakeNexus(NexusError("NEXUS_UPSTREAM", "secret detail", True)))
    approve(repo)
    r = c.post(f"/api/v1/public/cases/{CID}/advisory-audio")
    assert r.json()["status"] == "FAILED" and "secret detail" not in r.text
