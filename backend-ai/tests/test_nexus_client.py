import asyncio
import json

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.nexus.client import NexusClient, NexusError, parse_json_text

S = Settings(nexus_base_url="https://nexus.test/v1", nexus_api_key="SECRETKEY123", nexus_vision_model="vis",
             nexus_stt_model="stt", nexus_llm_model="llm", nexus_llm_model_b="llm-b", nexus_tts_model="tts", nexus_timeout_s=5)


def client(handler, retries=0):
    return NexusClient(S, transport=httpx.MockTransport(handler), retries=retries)


def chat_reply(text, pt=11, ct=7):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": pt, "completion_tokens": ct}})


class Out(BaseModel):
    crop: str
    confidence: float


def test_complete_json_validates_and_reports_tokens():
    seen = {}
    def h(req):
        seen["auth"] = req.headers["authorization"]; seen["body"] = json.loads(req.content)
        return chat_reply('```json\n{"crop":"tomato","confidence":0.8}\n```')
    r = asyncio.run(client(h).complete_json("sys", "usr", Out, model="llm-b"))
    assert r.data == {"crop": "tomato", "confidence": 0.8}
    assert (r.input_tokens, r.output_tokens) == (11, 7)
    assert seen["body"]["model"] == "llm-b" and seen["auth"] == "Bearer SECRETKEY123"


def test_invalid_json_and_schema_mismatch_raise():
    for text in ("not json at all", '{"crop": "tomato"}'):
        with pytest.raises(NexusError) as e:
            asyncio.run(client(lambda req, t=text: chat_reply(t)).complete_json("s", "u", Out))
        assert e.value.code == "INVALID_MODEL_OUTPUT"


def test_vision_sends_data_uri():
    seen = {}
    def h(req):
        seen["body"] = json.loads(req.content); return chat_reply('{"crop":"tomato","confidence":0.5}')
    asyncio.run(client(h).analyze_image(b"\xff\xd8\xff", "image/jpeg", "s", "u", Out))
    part = seen["body"]["messages"][1]["content"][1]
    assert part["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_transcribe_and_synthesize():
    def h(req):
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "namaskara"})
        return httpx.Response(200, content=b"ID3audio", headers={"content-type": "audio/mpeg"})
    c = client(h)
    assert asyncio.run(c.transcribe(b"abc", "audio/webm;codecs=opus", "kn")).data == "namaskara"
    a = asyncio.run(c.synthesize("hello"))
    assert a.audio == b"ID3audio" and a.mime == "audio/mpeg"


def test_error_mapping_and_key_never_leaks():
    for status, code in ((401, "NEXUS_AUTH"), (429, "NEXUS_RATE_LIMIT"), (500, "NEXUS_UPSTREAM"), (400, "NEXUS_BAD_REQUEST")):
        with pytest.raises(NexusError) as e:
            asyncio.run(client(lambda req, s=status: httpx.Response(s, text="bad SECRETKEY123")).complete_json("s", "u"))
        assert e.value.code == code and "SECRETKEY123" not in str(e.value)


def test_retry_then_success_and_timeout():
    calls = {"n": 0}
    def flaky(req):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else chat_reply("{}")
    assert asyncio.run(client(flaky, retries=1).complete_json("s", "u")).data == {}
    def slow(req): raise httpx.ReadTimeout("t")
    with pytest.raises(NexusError) as e:
        asyncio.run(client(slow).complete_json("s", "u"))
    assert e.value.code == "NEXUS_TIMEOUT"


def test_not_configured():
    c = NexusClient(Settings())
    with pytest.raises(NexusError) as e:
        asyncio.run(c.complete_json("s", "u"))
    assert e.value.code == "NEXUS_NOT_CONFIGURED"


def test_parse_json_text_tolerates_prose():
    assert parse_json_text('Here: {"a": 1} done') == {"a": 1}


def test_retries_with_max_completion_tokens_for_newer_models():
    bodies = []
    def h(req):
        b = json.loads(req.content); bodies.append(b)
        if "max_tokens" in b:
            return httpx.Response(400, text="Unsupported parameter: max_tokens. Use max_completion_tokens instead.")
        return chat_reply('{"ok": true}')
    r = asyncio.run(client(h).complete_json("s", "u"))
    assert r.data == {"ok": True}
    assert "max_completion_tokens" in bodies[1] and "temperature" not in bodies[1]


def test_tts_picks_polly_voice_by_language_and_rejects_kannada():
    seen = {}
    def h(req):
        seen["body"] = json.loads(req.content); return httpx.Response(200, content=b"ID3", headers={"content-type": "audio/mpeg"})
    polly = Settings(nexus_base_url="https://nexus.test/v1", nexus_api_key="K", nexus_tts_model="polly-standard", nexus_timeout_s=5)
    c = NexusClient(polly, transport=httpx.MockTransport(h), retries=0)
    asyncio.run(c.synthesize("namaste", "hi")); assert seen["body"]["voice"] == "Kajal"
    asyncio.run(c.synthesize("hello", "en")); assert seen["body"]["voice"] == "Joanna"
    with pytest.raises(NexusError) as e:
        asyncio.run(c.synthesize("namaskara", "kn"))
    assert e.value.code == "NEXUS_UNSUPPORTED_LANGUAGE"
