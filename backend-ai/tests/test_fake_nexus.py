import asyncio
import inspect

import pytest
from pydantic import BaseModel

from app.nexus.client import NexusAudio, NexusClient, NexusError, NexusResult
from tests.fakes import FakeNexusClient, ok


class Out(BaseModel):
    verdict: str


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("name", ["analyze_image", "transcribe", "complete_json", "synthesize"])
def test_fake_signatures_match_the_real_client(name):
    real = list(inspect.signature(getattr(NexusClient, name)).parameters)
    fake = list(inspect.signature(getattr(FakeNexusClient, name)).parameters)
    assert fake == real


def test_scripted_results_come_back_in_order_and_calls_are_recorded():
    fake = FakeNexusClient(complete=[{"a": 1}, ok({"b": 2}, model="m2", input_tokens=7)])
    first = run(fake.complete_json("sys", "usr"))
    second = run(fake.complete_json("sys", "usr2", model="m2"))
    assert first.data == {"a": 1} and isinstance(first, NexusResult)
    assert second.data == {"b": 2} and second.model == "m2" and second.input_tokens == 7
    assert fake.count("complete_json") == 2 and fake.calls[1][1]["user"] == "usr2"


def test_every_method_is_scriptable():
    fake = FakeNexusClient(image=[{"verdict": "SUITABLE"}], transcribe=["namaste"], synthesize=[b"ID3"])
    assert run(fake.analyze_image(b"img", "image/jpeg", "s", "u", Out)).data == {"verdict": "SUITABLE"}
    assert run(fake.transcribe(b"aud", "audio/wav", language_hint="kn")).data == "namaste"
    audio = run(fake.synthesize("hello", "hi"))
    assert isinstance(audio, NexusAudio) and audio.audio == b"ID3" and audio.input_chars == 5
    assert fake.calls[1][1]["language_hint"] == "kn"


def test_json_is_validated_against_the_schema_like_the_real_client():
    fake = FakeNexusClient(complete=[{"wrong": 1}, '```json\n{"verdict": "ok"}\n```'])
    with pytest.raises(NexusError) as e:
        run(fake.complete_json("s", "u", Out))
    assert e.value.code == "INVALID_MODEL_OUTPUT"
    assert run(fake.complete_json("s", "u", Out)).data == {"verdict": "ok"}


def test_malformed_model_text_raises_invalid_output():
    fake = FakeNexusClient(complete=["this is not json"])
    with pytest.raises(NexusError) as e:
        run(fake.complete_json("s", "u"))
    assert e.value.code == "INVALID_MODEL_OUTPUT"


def test_scripted_exceptions_are_raised():
    fake = FakeNexusClient(transcribe=[NexusError("NEXUS_TIMEOUT", "timed out", True)])
    with pytest.raises(NexusError) as e:
        run(fake.transcribe(b"aud", "audio/wav"))
    assert e.value.code == "NEXUS_TIMEOUT" and e.value.retriable is True


def test_unscripted_call_fails_loudly():
    with pytest.raises(AssertionError):
        run(FakeNexusClient().complete_json("s", "u"))