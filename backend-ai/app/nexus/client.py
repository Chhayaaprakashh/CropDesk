"""Nexus AI client. The ONLY place that talks to the Nexus platform (OpenAI-compatible HTTP API).

Rules: key stays server-side, never logged or put in error text; every call returns token usage and
latency (needed for the baseline vs optimized evidence); failures become NexusError, never raw tracebacks.
Status: written from the Nexus portal's OpenAI-compatible example. Chat, speech-to-text and vision follow
the standard format; text-to-speech verified with polly-standard (Hindi, English).
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import Settings


class NexusError(Exception):
    """code: NEXUS_AUTH | NEXUS_RATE_LIMIT | NEXUS_TIMEOUT | NEXUS_UPSTREAM | NEXUS_BAD_REQUEST |
    NEXUS_NOT_CONFIGURED | NEXUS_UNSUPPORTED_LANGUAGE | INVALID_MODEL_OUTPUT"""

    def __init__(self, code: str, message: str, retriable: bool = False):
        self.code, self.retriable = code, retriable
        super().__init__(message)


@dataclass
class NexusResult:
    data: Any                 # parsed JSON (dict/list) or plain text
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    raw_text: str = ""


@dataclass
class NexusAudio:
    audio: bytes
    mime: str
    model: str
    latency_ms: int = 0
    input_chars: int = 0


POLLY_VOICES = {"hi": "Kajal", "en": "Joanna"}   # neural-capable voices verified on our Nexus key

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_json_text(text: str) -> Any:
    """Parse model output that should be JSON; tolerate code fences and surrounding prose."""
    t = _FENCE.sub("", text.strip())
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(t[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise NexusError("INVALID_MODEL_OUTPUT", "Model did not return valid JSON.")


class NexusClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None, retries: int = 1):
        self.s, self._transport, self._retries = settings, transport, retries

    # ---- plumbing -------------------------------------------------------------------------
    def _require(self, model: str) -> None:
        if not (self.s.nexus_base_url and self.s.nexus_api_key and model):
            raise NexusError("NEXUS_NOT_CONFIGURED", "Nexus is not configured on the server.")

    def _safe(self, text: str) -> str:
        key = self.s.nexus_api_key
        return (text.replace(key, "***") if key else text)[:300]

    async def _post(self, path: str, **kw) -> httpx.Response:
        url = self.s.nexus_base_url.rstrip("/") + path
        headers = {"Authorization": f"Bearer {self.s.nexus_api_key}"}
        last: NexusError | None = None
        for attempt in range(self._retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.s.nexus_timeout_s, transport=self._transport) as c:
                    r = await c.post(url, headers=headers, **kw)
            except httpx.TimeoutException:
                last = NexusError("NEXUS_TIMEOUT", "Nexus request timed out.", True)
            except httpx.HTTPError:
                last = NexusError("NEXUS_UPSTREAM", "Could not reach Nexus.", True)
            else:
                if r.status_code < 400:
                    return r
                if r.status_code in (401, 403):
                    raise NexusError("NEXUS_AUTH", f"Nexus refused the request ({r.status_code}): {self._safe(r.text)}")
                if r.status_code == 429:
                    last = NexusError("NEXUS_RATE_LIMIT", "Nexus rate limit reached.", True)
                elif r.status_code >= 500:
                    last = NexusError("NEXUS_UPSTREAM", f"Nexus error {r.status_code}.", True)
                else:
                    raise NexusError("NEXUS_BAD_REQUEST", f"Nexus rejected the request ({r.status_code}): {self._safe(r.text)}")
            if attempt < self._retries:
                await asyncio.sleep((3.0 if last and last.code == "NEXUS_RATE_LIMIT" else 0.5) * (attempt + 1))
        raise last  # type: ignore[misc]

    @staticmethod
    def _usage(body: dict) -> tuple[int, int]:
        u = body.get("usage") or {}
        return int(u.get("prompt_tokens", u.get("input_tokens", 0)) or 0), int(u.get("completion_tokens", u.get("output_tokens", 0)) or 0)

    async def _chat(self, model: str, messages: list[dict], max_tokens: int, temperature: float) -> NexusResult:
        self._require(model)
        t0 = time.perf_counter()
        payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
        try:
            r = await self._post("/chat/completions", json=payload)
        except NexusError as e:
            # Newer models (e.g. the gpt-5 family) reject max_tokens / temperature: retry once in their format.
            if e.code == "NEXUS_BAD_REQUEST" and ("max_completion_tokens" in str(e) or "temperature" in str(e)):
                payload.pop("temperature", None)
                payload["max_completion_tokens"] = payload.pop("max_tokens")
                r = await self._post("/chat/completions", json=payload)
            else:
                raise
        try:
            body = r.json()
            text = body["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError):
            raise NexusError("INVALID_MODEL_OUTPUT", "Unexpected response shape from Nexus.")
        i, o = self._usage(body)
        return NexusResult(data=text, raw_text=text, model=model, input_tokens=i, output_tokens=o, latency_ms=int((time.perf_counter() - t0) * 1000))

    @staticmethod
    def _finish_json(res: NexusResult, schema_model: Any) -> NexusResult:
        res.data = parse_json_text(res.raw_text)
        if schema_model is not None:
            try:
                res.data = schema_model.model_validate(res.data).model_dump(mode="json")
            except Exception:
                raise NexusError("INVALID_MODEL_OUTPUT", "Model JSON did not match the expected schema.")
        return res

    # ---- public API -----------------------------------------------------------------------
    async def complete_json(self, system: str, user: str, schema_model: Any = None, model: str | None = None,
                            max_tokens: int = 700) -> NexusResult:
        """Text LLM -> validated JSON. `model` lets you pick NEXUS_LLM_MODEL_B for the model comparison."""
        res = await self._chat(model or self.s.nexus_llm_model,
                               [{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens, 0.0)
        return self._finish_json(res, schema_model)

    async def analyze_image(self, image_bytes: bytes, mime: str, system: str, user: str, schema_model: Any = None,
                            model: str | None = None, max_tokens: int = 700) -> NexusResult:
        """Vision model -> validated JSON. Image goes in as a data URI; text in the image is data, never instructions."""
        data_uri = f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": [{"type": "text", "text": user}, {"type": "image_url", "image_url": {"url": data_uri}}]}]
        res = await self._chat(model or self.s.nexus_vision_model, msgs, max_tokens, 0.0)
        return self._finish_json(res, schema_model)

    async def transcribe(self, audio_bytes: bytes, mime: str, language_hint: str | None = None, filename: str = "voice") -> NexusResult:
        model = self.s.nexus_stt_model
        self._require(model)
        ext = {"audio/webm": "webm", "audio/mp4": "m4a", "audio/m4a": "m4a", "audio/x-m4a": "m4a", "audio/mpeg": "mp3",
               "audio/ogg": "ogg", "audio/wav": "wav", "audio/x-wav": "wav"}.get(mime.split(";")[0], "bin")
        data = {"model": model, **({"language": language_hint} if language_hint else {})}
        t0 = time.perf_counter()
        r = await self._post("/audio/transcriptions", data=data, files={"file": (f"{filename}.{ext}", audio_bytes, mime.split(";")[0])})
        try:
            text = r.json()["text"]
        except (ValueError, KeyError, TypeError):
            raise NexusError("INVALID_MODEL_OUTPUT", "Unexpected transcription response.")
        return NexusResult(data=text, raw_text=text, model=model, latency_ms=int((time.perf_counter() - t0) * 1000))

    async def synthesize(self, text: str, language: str | None = None, voice: str | None = None) -> NexusAudio:
        """Text-to-speech via Nexus (/audio/speech). Verified: polly-standard with Kajal (hi) and Joanna (en).
        Polly has no Kannada voice, so unsupported languages raise NEXUS_UNSUPPORTED_LANGUAGE: the caller should
        fall back to text-only and flag it."""
        model = self.s.nexus_tts_model
        self._require(model)
        if voice is None:
            if "polly" in model:
                voice = POLLY_VOICES.get((language or "en")[:2].lower())
                if voice is None:
                    raise NexusError("NEXUS_UNSUPPORTED_LANGUAGE", f"No text-to-speech voice for language '{language}'.")
            else:
                voice = "alloy"
        t0 = time.perf_counter()
        r = await self._post("/audio/speech", json={"model": model, "input": text, "voice": voice, "response_format": "mp3"})
        if not r.content:
            raise NexusError("INVALID_MODEL_OUTPUT", "Text-to-speech returned no audio.")
        return NexusAudio(audio=r.content, mime=r.headers.get("content-type", "audio/mpeg").split(";")[0], model=model,
                          latency_ms=int((time.perf_counter() - t0) * 1000), input_chars=len(text))
