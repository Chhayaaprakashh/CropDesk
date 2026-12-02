"""A scripted fake Nexus client for tests. No network, no keys.

It mirrors the real app.nexus.client.NexusClient (same method names and parameters) and reuses
its types, so pipeline code tested against the fake also works with the real client.
"""
from __future__ import annotations

from typing import Any

from app.nexus.client import NexusAudio, NexusError, NexusResult, parse_json_text


def ok(data: Any, model: str = "fake-model", input_tokens: int = 10,
       output_tokens: int = 5, latency_ms: int = 1) -> NexusResult:
    return NexusResult(data=data, model=model, input_tokens=input_tokens,
                       output_tokens=output_tokens, latency_ms=latency_ms)


class FakeNexusClient:
    """Each method pops the next scripted item from its queue.

    An item can be:
      - a NexusResult / NexusAudio (returned as is),
      - a dict (JSON methods) or str (transcribe), wrapped with ok(),
      - a str for the JSON methods: treated as raw model text and parsed like the real client does,
        so a malformed string raises NexusError("INVALID_MODEL_OUTPUT"),
      - bytes for synthesize,
      - an Exception instance (raised, to simulate failures).
    If a pydantic class is passed as schema_model, JSON output is validated against it, as the
    real client does. Every call is recorded in `calls` as (method_name, arguments).
    """

    def __init__(self, *, image=(), transcribe=(), complete=(), synthesize=()):
        self._queues = {
            "analyze_image": list(image), "transcribe": list(transcribe),
            "complete_json": list(complete), "synthesize": list(synthesize),
        }
        self.calls: list[tuple[str, dict]] = []

    def count(self, method: str) -> int:
        return sum(1 for name, _ in self.calls if name == method)

    def _pop(self, method: str, args: dict):
        self.calls.append((method, args))
        queue = self._queues[method]
        if not queue:
            raise AssertionError(f"FakeNexusClient: no scripted response left for {method}()")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def _json(self, method: str, args: dict, schema_model) -> NexusResult:
        item = self._pop(method, args)
        if isinstance(item, NexusResult):
            return item
        data = parse_json_text(item) if isinstance(item, str) else item
        if schema_model is not None:
            try:
                data = schema_model.model_validate(data).model_dump(mode="json")
            except Exception:
                raise NexusError("INVALID_MODEL_OUTPUT", "Model JSON did not match the expected schema.")
        return ok(data)

    async def complete_json(self, system, user, schema_model=None, model=None, max_tokens=700):
        return self._json("complete_json", dict(system=system, user=user, schema_model=schema_model,
                                                model=model, max_tokens=max_tokens), schema_model)

    async def analyze_image(self, image_bytes, mime, system, user, schema_model=None, model=None,
                            max_tokens=700):
        return self._json("analyze_image", dict(image_bytes=image_bytes, mime=mime, system=system,
                                                user=user, schema_model=schema_model, model=model,
                                                max_tokens=max_tokens), schema_model)

    async def transcribe(self, audio_bytes, mime, language_hint=None, filename="voice"):
        item = self._pop("transcribe", dict(audio_bytes=audio_bytes, mime=mime,
                                            language_hint=language_hint, filename=filename))
        return item if isinstance(item, NexusResult) else ok(item)

    async def synthesize(self, text, language=None, voice=None):
        item = self._pop("synthesize", dict(text=text, language=language, voice=voice))
        if isinstance(item, NexusAudio):
            return item
        return NexusAudio(audio=bytes(item), mime="audio/mpeg", model="fake-tts", input_chars=len(text))