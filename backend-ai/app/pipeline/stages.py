"""Image quality gate, vision stage and context stage.

Stages never raise for model problems: they return StageResult(ok=False, error_code=<EscalationCode value>)
so the analyzer can turn any failure into an escalation instead of a crash. All Nexus calls go through the
client (or the model runner, if it exposes the same methods)."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Annotated, Awaitable, Callable, Literal

from PIL import Image, ImageFilter, ImageStat
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.grounding.symptoms import SymptomVocabulary
from app.nexus.client import NexusError, NexusResult
from app.pipeline.prompts import (VISION_USER, build_context_system, build_context_user,
                                  build_vision_system, prompt_version)
from app.schemas.enums import EscalationCode

BLUR_THRESHOLD = 50.0   # uncalibrated starting value: tune it on your own test photos (see sharpness_score)
Short = Annotated[str, Field(max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RawSymptom(_Strict):
    id: str
    confidence: float = Field(ge=0, le=1)


class RawVision(_Strict):
    quality: Literal["good", "blurry", "unusable"]
    crop_seen: Short
    symptoms: list[RawSymptom] = Field(max_length=30)


class RawContext(_Strict):
    crop_age_days: int | None = Field(default=None, ge=0, le=1500)
    weather_tags: list[Short] = Field(default_factory=list, max_length=10)
    reported_symptoms: list[Short] = Field(default_factory=list, max_length=10)
    practices: list[Short] = Field(default_factory=list, max_length=10)
    source_quote: str | None = Field(default=None, max_length=300)


@dataclass
class StageResult:
    ok: bool
    data: BaseModel | None = None
    notes: list[str] = field(default_factory=list)
    error_code: str | None = None          # an EscalationCode value when ok is False
    usage: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------- image gate (code, not AI)
def _edge_variance(img: Image.Image) -> float:
    gray = img.convert("L")
    gray.thumbnail((512, 512))
    edges = gray.filter(ImageFilter.FIND_EDGES)
    w, h = edges.size
    edges = edges.crop((2, 2, w - 2, h - 2))   # Pillow leaves the outer pixels unfiltered: ignore them
    return float(ImageStat.Stat(edges).var[0])


def sharpness_score(data: bytes) -> float:
    """Higher = sharper. Run it on your good and blurry photos to choose BLUR_THRESHOLD."""
    img = Image.open(io.BytesIO(data))
    img.load()
    return _edge_variance(img)


def prepare_image(data: bytes, *, min_side: int = 224, blur_threshold: float = BLUR_THRESHOLD,
                  max_side: int = 1024) -> tuple[bytes | None, str | None]:
    """Return (jpeg bytes ready to send, None) or (None, reason). Downscaling saves tokens and latency."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return None, "UNREADABLE_IMAGE"
    if min(img.size) < min_side:
        return None, "IMAGE_TOO_SMALL"
    if _edge_variance(img) < blur_threshold:
        return None, "BLURRY_IMAGE"
    rgb = img.convert("RGB")
    rgb.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=85)
    return buf.getvalue(), None


# ---------------------------------------------------------------- shared call + validation
async def _call_checked(stage: str, version: str, usage: list[dict], raw_model: type[BaseModel],
                        make_call: Callable[[], Awaitable[NexusResult]]):
    """One retry, only for invalid model output. Network retries already happen inside the client."""
    code = EscalationCode.INVALID_MODEL_OUTPUT.value
    for _ in range(2):
        try:
            res = await make_call()
        except NexusError as e:
            if e.code == "INVALID_MODEL_OUTPUT":
                code = EscalationCode.INVALID_MODEL_OUTPUT.value
                continue
            return None, EscalationCode.MODEL_FAILURE.value
        usage.append({"stage": stage, "model": res.model, "prompt_version": version,
                      "input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
                      "latency_ms": res.latency_ms})
        try:
            return raw_model.model_validate(res.data), None
        except ValidationError:
            code = EscalationCode.INVALID_MODEL_OUTPUT.value
    return None, code


# ---------------------------------------------------------------- stages
async def run_vision(client, vocab: SymptomVocabulary, image_bytes: bytes, *, model: str | None = None,
                     compact: bool = False, blur_threshold: float = BLUR_THRESHOLD) -> StageResult:
    prepared, reason = prepare_image(image_bytes, blur_threshold=blur_threshold)
    if prepared is None:
        return StageResult(False, notes=[reason], error_code=EscalationCode.IMAGE_UNUSABLE.value)
    version, usage = prompt_version(compact), []
    system = build_vision_system(vocab, compact)
    raw, code = await _call_checked("vision", version, usage, RawVision, lambda: client.analyze_image(
        prepared, "image/jpeg", system=system, user=VISION_USER, schema_model=RawVision, model=model, max_tokens=400))
    if raw is None:
        return StageResult(False, error_code=code, usage=usage)
    known, best, notes = set(vocab.symptom_ids()), {}, []
    for s in raw.symptoms:
        if s.id not in known:
            notes.append(f"DROPPED_UNKNOWN_SYMPTOM:{s.id}")
            continue
        best[s.id] = max(best.get(s.id, 0.0), s.confidence)
    raw.symptoms = [RawSymptom(id=i, confidence=c) for i, c in best.items()]
    return StageResult(True, raw, notes, usage=usage)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


async def run_context(client, vocab: SymptomVocabulary, transcript: str | None, form_notes: str | None = None, *,
                      model: str | None = None, compact: bool = False) -> StageResult:
    transcript, form_notes = (transcript or "").strip(), (form_notes or "").strip()
    if not transcript and not form_notes:
        return StageResult(True, RawContext(), ["NO_TEXT_INPUT"])      # nothing to read: skip the call
    version, usage = prompt_version(compact), []
    system, user = build_context_system(vocab, compact), build_context_user(transcript, form_notes)
    raw, code = await _call_checked("context", version, usage, RawContext, lambda: client.complete_json(
        system=system, user=user, schema_model=RawContext, model=model, max_tokens=400))
    if raw is None:
        return StageResult(False, error_code=code, usage=usage)
    notes, allowed = [], {t.id for t in vocab.data.context_tags}
    notes += [f"DROPPED_UNKNOWN_WEATHER_TAG:{t}" for t in raw.weather_tags if t not in allowed]
    raw.weather_tags = [t for t in raw.weather_tags if t in allowed]
    if raw.source_quote and _norm(raw.source_quote) not in _norm(transcript + " " + form_notes):
        notes.append("QUOTE_NOT_IN_SOURCE")                            # hallucination guard
        raw.crop_age_days, raw.weather_tags, raw.source_quote = None, [], None
    elif not raw.source_quote and (raw.crop_age_days is not None or raw.weather_tags):
        notes.append("NO_SUPPORTING_QUOTE")
    return StageResult(True, raw, notes, usage=usage)