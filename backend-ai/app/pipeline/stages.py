"""Image quality gate, vision stage and context stage.

Every model call goes through ModelRunner (validation, one retry, usage log). Stages never raise for
model problems: they return StageResult(ok=False, error_code=<EscalationCode value>) so the analyzer
turns any failure into an escalation instead of a crash."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Annotated, Literal

from PIL import Image, ImageFilter, ImageStat
from pydantic import BaseModel, ConfigDict, Field

from app.grounding.symptoms import SymptomVocabulary
from app.pipeline.prompts import (VISION_USER, build_context_system, build_context_user,
                                  build_vision_system, prompt_version)
from app.schemas.enums import EscalationCode
from app.services.model_runner import ModelFailure, ModelRunner

BLUR_THRESHOLD = 50.0   # uncalibrated starting value: tune it with sharpness_score on your own photos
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
    prompt_version: str = ""


# ---------------------------------------------------------------- image gate (code, not AI)
def _edge_variance(img: Image.Image) -> float:
    gray = img.convert("L")
    gray.thumbnail((512, 512))
    edges = gray.filter(ImageFilter.FIND_EDGES)
    w, h = edges.size
    edges = edges.crop((2, 2, w - 2, h - 2))   # Pillow leaves the outer pixels unfiltered: ignore them
    return float(ImageStat.Stat(edges).var[0])


def sharpness_score(data: bytes) -> float:
    """Higher = sharper. Run it on good and blurry photos to choose BLUR_THRESHOLD."""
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


# ---------------------------------------------------------------- stages
async def run_vision(runner: ModelRunner, vocab: SymptomVocabulary, image_bytes: bytes, *, model: str | None = None,
                     compact: bool = False, blur_threshold: float = BLUR_THRESHOLD,
                     case_id: str | None = None, correlation_id: str | None = None) -> StageResult:
    version = prompt_version(compact)
    prepared, reason = prepare_image(image_bytes, blur_threshold=blur_threshold)
    if prepared is None:
        return StageResult(False, notes=[reason], error_code=EscalationCode.IMAGE_UNUSABLE.value, prompt_version=version)
    try:
        res = await runner.image("vision", prepared, "image/jpeg", build_vision_system(vocab, compact), VISION_USER,
                                 RawVision, model=model, case_id=case_id, correlation_id=correlation_id, max_tokens=400)
    except ModelFailure as e:
        return StageResult(False, error_code=e.escalation_code.value, prompt_version=version)
    raw = RawVision.model_validate(res.data)
    known, best, notes = set(vocab.symptom_ids()), {}, []
    for s in raw.symptoms:
        if s.id not in known:
            notes.append(f"DROPPED_UNKNOWN_SYMPTOM:{s.id}")
            continue
        best[s.id] = max(best.get(s.id, 0.0), s.confidence)
    raw.symptoms = [RawSymptom(id=i, confidence=c) for i, c in best.items()]
    return StageResult(True, raw, notes, prompt_version=version)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


async def run_context(runner: ModelRunner, vocab: SymptomVocabulary, transcript: str | None,
                      form_notes: str | None = None, *, model: str | None = None, compact: bool = False,
                      case_id: str | None = None, correlation_id: str | None = None) -> StageResult:
    version = prompt_version(compact)
    transcript, form_notes = (transcript or "").strip(), (form_notes or "").strip()
    if not transcript and not form_notes:
        return StageResult(True, RawContext(), ["NO_TEXT_INPUT"], prompt_version=version)   # nothing to read
    try:
        res = await runner.json("context", build_context_system(vocab, compact),
                                build_context_user(transcript, form_notes), RawContext, model=model,
                                case_id=case_id, correlation_id=correlation_id, max_tokens=400)
    except ModelFailure as e:
        return StageResult(False, error_code=e.escalation_code.value, prompt_version=version)
    raw = RawContext.model_validate(res.data)
    notes, allowed = [], {t.id for t in vocab.data.context_tags}
    notes += [f"DROPPED_UNKNOWN_WEATHER_TAG:{t}" for t in raw.weather_tags if t not in allowed]
    raw.weather_tags = [t for t in raw.weather_tags if t in allowed]
    if raw.source_quote and _norm(raw.source_quote) not in _norm(transcript + " " + form_notes):
        notes.append("QUOTE_NOT_IN_SOURCE")                            # hallucination guard
        raw.crop_age_days, raw.weather_tags, raw.source_quote = None, [], None
    elif not raw.source_quote and (raw.crop_age_days is not None or raw.weather_tags):
        notes.append("NO_SUPPORTING_QUOTE")
    return StageResult(True, raw, notes, prompt_version=version)