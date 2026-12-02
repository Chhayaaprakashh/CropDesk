import asyncio

import pytest
from pydantic import BaseModel

from app.nexus.client import NexusError
from app.schemas.enums import EscalationCode
from app.services.model_runner import RETRY_HINT, ModelFailure, ModelRunner
from app.services.usage_log import UsageLog, read_usage_file, summarize
from tests.fakes import FakeNexusClient, ok

SECRET = "SECRET-FARMER-TEXT-12345"


class Out(BaseModel):
    verdict: str


def run(coro):
    return asyncio.run(coro)


def runner(fake, log=None):
    return ModelRunner(fake, log or UsageLog())


def test_success_returns_data_and_logs_one_record():
    log = UsageLog()
    fake = FakeNexusClient(complete=[ok({"verdict": "yes"}, model="nova-micro", input_tokens=120, output_tokens=30, latency_ms=250)])
    res = run(runner(fake, log).json("context", "sys", "usr", Out, case_id="case_aaaaaaaaaaaa", correlation_id="c1"))
    assert res.data == {"verdict": "yes"}
    (r,) = log.records
    assert (r.stage, r.method, r.model, r.input_tokens, r.output_tokens, r.latency_ms) == ("context", "complete_json", "nova-micro", 120, 30, 250)
    assert r.attempt == 1 and r.success and r.case_id == "case_aaaaaaaaaaaa" and r.correlation_id == "c1"


def test_invalid_output_is_retried_once_with_a_hint():
    log = UsageLog()
    fake = FakeNexusClient(complete=[{"wrong": 1}, {"verdict": "ok"}])
    res = run(runner(fake, log).json("context", "sys", "usr", Out))
    assert res.data == {"verdict": "ok"} and fake.count("complete_json") == 2
    assert RETRY_HINT not in fake.calls[0][1]["system"] and RETRY_HINT in fake.calls[1][1]["system"]
    assert [(r.attempt, r.success, r.error_code) for r in log.records] == [(1, False, "INVALID_MODEL_OUTPUT"), (2, True, None)]


def test_invalid_output_twice_becomes_an_escalation_failure():
    log = UsageLog()
    fake = FakeNexusClient(complete=[{"wrong": 1}, "not json"])
    with pytest.raises(ModelFailure) as e:
        run(runner(fake, log).json("context", "sys", "usr", Out))
    assert e.value.escalation_code == EscalationCode.INVALID_MODEL_OUTPUT and e.value.stage == "context"
    assert fake.count("complete_json") == 2 and len(log.records) == 2 and not any(r.success for r in log.records)


def test_other_failures_are_not_retried_by_the_runner():
    log = UsageLog()
    fake = FakeNexusClient(complete=[NexusError("NEXUS_TIMEOUT", "timed out", True), {"verdict": "never reached"}])
    with pytest.raises(ModelFailure) as e:
        run(runner(fake, log).json("context", "sys", "usr", Out))
    assert e.value.escalation_code == EscalationCode.MODEL_FAILURE and e.value.nexus_code == "NEXUS_TIMEOUT"
    assert fake.count("complete_json") == 1 and log.records[0].error_code == "NEXUS_TIMEOUT"


def test_image_and_transcribe_are_logged_with_their_stage():
    log = UsageLog()
    fake = FakeNexusClient(image=[{"verdict": "SUITABLE"}], transcribe=["namaste"])
    r = runner(fake, log)
    assert run(r.image("vision", b"img", "image/jpeg", "sys", "usr", Out)).data == {"verdict": "SUITABLE"}
    assert run(r.transcribe("speech_to_text", b"aud", "audio/wav", language_hint="kn")).data == "namaste"
    assert [(x.stage, x.method) for x in log.records] == [("vision", "analyze_image"), ("speech_to_text", "transcribe")]


def test_transcribe_failure_is_not_retried():
    fake = FakeNexusClient(transcribe=[NexusError("INVALID_MODEL_OUTPUT", "bad"), "never reached"])
    with pytest.raises(ModelFailure):
        run(runner(fake).transcribe("speech_to_text", b"aud", "audio/wav"))
    assert fake.count("transcribe") == 1


def test_unsupported_tts_language_maps_to_its_own_escalation_code():
    fake = FakeNexusClient(synthesize=[NexusError("NEXUS_UNSUPPORTED_LANGUAGE", "no voice")])
    with pytest.raises(ModelFailure) as e:
        run(runner(fake).speech("tts", "namaskara", "kn"))
    assert e.value.escalation_code == EscalationCode.UNSUPPORTED_LANGUAGE


def test_speech_logs_characters():
    log = UsageLog()
    run(runner(FakeNexusClient(synthesize=[b"ID3"]), log).speech("tts", "hello", "en"))
    assert log.records[0].input_chars == 5 and log.records[0].method == "synthesize"


def test_log_file_has_one_json_line_per_call_and_never_user_text(tmp_path):
    path = tmp_path / "var" / "usage.jsonl"
    log = UsageLog(path)
    fake = FakeNexusClient(complete=[{"wrong": SECRET}, {"verdict": "ok"}], transcribe=[SECRET])
    r = runner(fake, log)
    run(r.json("context", "sys " + SECRET, "user " + SECRET, Out))
    run(r.transcribe("speech_to_text", b"aud", "audio/wav"))
    text = path.read_text(encoding="utf-8")
    assert SECRET not in text and len(text.splitlines()) == 3
    assert [x.stage for x in read_usage_file(path)] == ["context", "context", "speech_to_text"]


def test_failure_message_never_contains_user_text():
    fake = FakeNexusClient(complete=[{"wrong": SECRET}, {"wrong": SECRET}])
    with pytest.raises(ModelFailure) as e:
        run(runner(fake).json("context", "sys " + SECRET, "user " + SECRET, Out))
    assert SECRET not in str(e.value)


def test_a_log_write_failure_never_breaks_the_call(tmp_path):
    log = UsageLog(tmp_path)  # a directory, so the file cannot be opened
    fake = FakeNexusClient(complete=[{"verdict": "ok"}])
    assert run(runner(fake, log).json("context", "s", "u", Out)).data == {"verdict": "ok"}
    assert len(log.records) == 1


def test_summary_groups_by_stage_and_model():
    log = UsageLog()
    fake = FakeNexusClient(complete=[ok({"verdict": "a"}, model="m1", input_tokens=100, output_tokens=10, latency_ms=100),
                                     ok({"verdict": "b"}, model="m1", input_tokens=300, output_tokens=20, latency_ms=300),
                                     ok({"verdict": "c"}, model="m2", input_tokens=50, output_tokens=5, latency_ms=50)])
    r = runner(fake, log)
    for _ in range(3):
        run(r.json("context", "s", "u", Out))
    s = {(x["stage"], x["model"]): x for x in summarize(log.records)}
    assert s[("context", "m1")]["calls"] == 2 and s[("context", "m1")]["input_tokens"] == 400
    assert s[("context", "m1")]["avg_latency_ms"] == 200 and s[("context", "m1")]["max_latency_ms"] == 300
    assert s[("context", "m2")]["output_tokens"] == 5