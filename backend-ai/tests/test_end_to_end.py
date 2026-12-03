"""Whole journey through the real routes: farmer report -> pipeline -> officer review -> farmer advisory + audio.
Nexus is faked; reference and vocabulary are the small test fixtures (VERIFIED), so results do not depend on data/."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.staff_auth import StaffAuth, StaffUser
from app.main import create_app
from app.nexus.client import NexusAudio
from app.pipeline.advisory import ReferenceData
from app.pipeline.analyzer import PipelineAnalyzer, build_pipeline_analyzer
from app.repositories.base import InMemoryCaseRepository
from app.schemas.enums import Role
from app.services.media_store import InMemoryMediaStore
from app.services.model_runner import ModelRunner
from tests.test_advisory import make_vocab, raw_ref
from tests.test_analyzer import CTX_45, VISION_OK, Fake
from tests.test_stages import flat_png, sharp_png

TTS = Settings(nexus_base_url="https://n.test/v1", nexus_api_key="k", nexus_tts_model="polly-standard")


class FakeNexus(Fake):
    async def synthesize(self, text, language=None, voice=None):
        self.spoken = text
        return NexusAudio(audio=b"ID3audio", mime="audio/mpeg", model="polly-standard")


def build(fake, raw=None):
    analyzer = PipelineAnalyzer(ModelRunner(fake), make_vocab(), ReferenceData.model_validate(raw or raw_ref()))
    auth = StaffAuth("s" * 32, [StaffUser("officer", "pw-officer", Role.EXTENSION_OFFICER)])
    app = create_app(TTS, InMemoryCaseRepository(), analyzer=analyzer, media=InMemoryMediaStore(), staff_auth=auth, nexus=fake)
    return TestClient(app)


def submit(c, image, audio=None, language="en"):
    payload = ('{"farm": {"farmer_id": "f_1", "crop": "tomato", "growth_stage": "vegetative", "farmer_language": "%s"}, '
               '"client_request_id": "req-%s"}' % (language, uuid.uuid4().hex[:10]))
    files = {"image": ("leaf.png", image, "image/png")}
    if audio:
        files["audio"] = ("voice.webm", audio, "audio/webm")
    return c.post("/api/v1/public/cases", data={"payload": payload}, files=files)


def officer(c):
    tok = c.post("/api/v1/auth/login", json={"username": "officer", "password": "pw-officer"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_happy_journey_from_report_to_farmer_audio():
    fake = FakeNexus(VISION_OK, CTX_45)
    c = build(fake)
    r = submit(c, sharp_png(), audio=b"voicebytes")
    assert r.status_code == 200 and r.json()["status"] == "PENDING_REVIEW"
    cid = r.json()["case_id"]

    # farmer sees nothing until approval
    assert c.get(f"/api/v1/public/cases/{cid}/status").json()["advisory"] is None
    assert c.post(f"/api/v1/public/cases/{cid}/advisory-audio").status_code == 409

    # officer: list, photo, voice note, case card
    h = officer(c)
    assert cid in [x["case_id"] for x in c.get("/api/v1/cases", headers=h).json()]
    assert c.get(f"/api/v1/cases/{cid}/image", headers=h).status_code == 200
    assert c.get(f"/api/v1/cases/{cid}/audio", headers=h).content == b"voicebytes"
    card = c.get(f"/api/v1/cases/{cid}", headers=h).json()
    assert card["possible_causes"][0]["cause"] == "Early blight"
    adv = card["proposed_advisory"]
    assert adv["safety_instructions"] and adv["citations"]

    # officer approves; farmer now sees text (no reviewer data) and gets audio that includes the safety text
    assert c.post(f"/api/v1/cases/{cid}/approve", headers=h, json={"advisory_version": adv["version"]}).status_code == 200
    s = c.get(f"/api/v1/public/cases/{cid}/status").json()
    assert s["status"] == "APPROVED" and s["advisory"]["text"] and "reviewer" not in str(s)
    audio = c.post(f"/api/v1/public/cases/{cid}/advisory-audio").json()
    assert audio["status"] == "GENERATED" and "GENERAL SAFETY TEXT" in fake.spoken
    assert c.get(audio["audio_ref"]).content == b"ID3audio"


def test_blurry_photo_escalates_and_cannot_be_approved():
    c = build(FakeNexus())
    r = submit(c, flat_png())
    assert r.json()["status"] == "ESCALATED"
    cid = r.json()["case_id"]
    s = c.get(f"/api/v1/public/cases/{cid}/status").json()
    assert s["advisory"] is None and s["needs_from_farmer"]
    h = officer(c)
    assert c.get(f"/api/v1/cases/{cid}", headers=h).json()["escalation_required"] is True
    assert c.post(f"/api/v1/cases/{cid}/approve", headers=h, json={"advisory_version": 1}).status_code in (409, 422)


def test_unverified_reference_escalates_instead_of_drafting_advice():
    raw = raw_ref()
    for d in raw["diseases"]:
        d["status"] = "TEMPLATE"
    c = build(FakeNexus(VISION_OK), raw=raw)
    r = submit(c, sharp_png())
    assert r.json()["status"] == "ESCALATED"
    assert c.get(f"/api/v1/public/cases/{r.json()['case_id']}/status").json()["advisory"] is None


def test_real_data_files_load_together():
    """The repo's own reference and symptom vocabulary must agree (the real analyzer refuses to start otherwise)."""
    analyzer = build_pipeline_analyzer(Fake())
    assert analyzer.reference.diseases and analyzer.vocab.symptom_ids()
