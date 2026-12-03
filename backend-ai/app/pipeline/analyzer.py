"""PipelineAnalyzer (task 6): the one object behind POST /cases/analyze.

It reads the photo and voice note, scores possible causes in code, applies the escalation rules and
(only when nothing needs an expert) drafts an advisory from the verified reference. It returns a
CaseRecord and saves nothing: the route saves the record and the media and handles idempotency.

Any model failure becomes an escalation reason, never a crash or a guess. Messages in reasons are fixed
text: they never contain farmer text, transcript text or model output.
"""
from __future__ import annotations

import secrets
from datetime import date, datetime, timezone
from typing import Callable

from app.grounding.symptoms import SymptomVocabulary, load_vocabulary
from app.nexus.client import NexusClient
from app.pipeline.advisory import ReferenceData, build_advisory, load_reference
from app.pipeline.stages import BLUR_THRESHOLD, RawContext, StageResult, run_context, run_vision
from app.repositories.base import CaseRecord
from app.safety.escalation import Evidence, evaluate, find_conflicts
from app.safety.injection import scan_all
from app.schemas.enums import (CaseStatus, EscalationCode, ImageSuitability, ProcessingStatus,
                               ReviewStatus)
from app.schemas.v1 import (AudioAnalysis, AuditEntry, CaseAnalysisRequest, CaseAnalysisResponse,
                            EscalationReason, ImageAnalysis, ObservedSymptom)
from app.services.model_runner import ModelFailure, ModelRunner
from app.services.usage_log import UsageLog

_MODEL_CODES = {EscalationCode.MODEL_FAILURE.value, EscalationCode.INVALID_MODEL_OUTPUT.value,
                EscalationCode.UNSUPPORTED_LANGUAGE.value}

_IMAGE_WHY = {
    "BLURRY_IMAGE": "The photo is too blurry to read.",
    "IMAGE_TOO_SMALL": "The photo is too small to read.",
    "UNREADABLE_IMAGE": "The photo file could not be read as an image.",
}


def _reason(code: EscalationCode, message: str) -> EscalationReason:
    return EscalationReason(code=code, message=message[:500])


def _model_reason(error_code: str | None, what: str) -> EscalationReason:
    try:
        code = EscalationCode(error_code) if error_code in _MODEL_CODES else EscalationCode.MODEL_FAILURE
    except ValueError:
        code = EscalationCode.MODEL_FAILURE
    return _reason(code, f"The {what} could not be processed because the model call failed.")


class PipelineAnalyzer:
    def __init__(self, runner: ModelRunner, vocab: SymptomVocabulary, reference: ReferenceData, *,
                 vision_model: str | None = None, context_model: str | None = None,
                 compact_prompts: bool = False, blur_threshold: float = BLUR_THRESHOLD,
                 today: Callable[[], date] = date.today):
        self.runner, self.vocab, self.reference = runner, vocab, reference
        self.vision_model, self.context_model = vision_model, context_model
        self.compact, self.blur_threshold, self.today = compact_prompts, blur_threshold, today

    # ------------------------------------------------------------------ photo
    def _read_vision(self, vision: StageResult):
        """Return (ImageAnalysis | None, suitability | None, confidence | None, crop_seen | None, observed, reason | None)."""
        if vision.ok:
            raw = vision.data
            observed = {s.id: s.confidence for s in raw.symptoms}
            seen = raw.crop_seen.strip().casefold()
            if seen == "not_a_plant":
                suitability = ImageSuitability.IRRELEVANT
            elif raw.quality != "good":
                suitability = ImageSuitability.POOR_QUALITY
            else:
                suitability = ImageSuitability.SUITABLE
            confidence = max(observed.values(), default=0.0)   # self-reported, never calibrated
            limits = []
            if any(n.startswith("DROPPED_") for n in vision.notes):
                limits.append("Some items the model returned were not in the fixed vocabulary and were ignored.")
            analysis = ImageAnalysis(
                suitability=suitability, quality_notes=f"The model rated the photo quality as '{raw.quality}'.",
                symptoms=[ObservedSymptom(description=self.vocab.describe(i) or i, source="image") for i in observed],
                model_reported_confidence=confidence, confidence_is_calibrated=False, limitations=limits)
            crop_seen = None if seen in ("", "unknown", "not_a_plant") else seen
            return analysis, suitability, confidence, crop_seen, observed, None
        if vision.error_code == EscalationCode.IMAGE_UNUSABLE.value:
            why = vision.notes[0] if vision.notes else ""
            suitability = ImageSuitability.UNSUPPORTED if why == "UNREADABLE_IMAGE" else ImageSuitability.POOR_QUALITY
            analysis = ImageAnalysis(suitability=suitability, quality_notes=_IMAGE_WHY.get(why, "The photo could not be used."),
                                     symptoms=[], limitations=["No model call was made for this photo."])
            return analysis, suitability, None, None, {}, None
        return None, None, None, None, {}, _model_reason(vision.error_code, "photo")

    # ------------------------------------------------------------------ main entry
    async def analyze(self, req: CaseAnalysisRequest, image: bytes, image_mime: str,
                      audio: bytes | None, audio_mime: str | None, correlation_id: str) -> CaseRecord:
        farm = req.farm
        case_id = "case_" + secrets.token_hex(6)
        stage_reasons: list[EscalationReason] = []
        model_failed = False

        # 1. photo
        vision = await run_vision(self.runner, self.vocab, image, model=self.vision_model, compact=self.compact,
                                  blur_threshold=self.blur_threshold, case_id=case_id, correlation_id=correlation_id)
        image_analysis, suitability, confidence, crop_seen, observed, vision_reason = self._read_vision(vision)
        if vision_reason is not None:
            stage_reasons.append(vision_reason)
            model_failed = True

        # 2. voice note
        transcript: str | None = None
        audio_ok: bool | None = None
        if audio:
            hint = farm.farmer_language.split("-")[0] if farm.farmer_language else None
            try:
                res = await self.runner.transcribe("speech_to_text", audio, audio_mime or "application/octet-stream",
                                                   language_hint=hint, case_id=case_id, correlation_id=correlation_id)
                transcript = str(res.data or "").strip()[:8000]
                audio_ok = bool(transcript)
            except ModelFailure as e:
                transcript, audio_ok, model_failed = "", False, True
                stage_reasons.append(_model_reason(e.escalation_code.value, "voice note"))

        # 3. context from the transcript and the form (read as untrusted data)
        form_text = "\n".join(p for p in (farm.farmer_notes,
                                          f"Recent weather: {farm.recent_weather}" if farm.recent_weather else None) if p)
        ctx = await run_context(self.runner, self.vocab, transcript, form_text, model=self.context_model,
                                compact=self.compact, case_id=case_id, correlation_id=correlation_id)
        if ctx.ok:
            raw_ctx: RawContext = ctx.data
        else:
            raw_ctx = RawContext()
            model_failed = True
            stage_reasons.append(_model_reason(ctx.error_code, "farmer report"))
        ambiguities = []
        if "QUOTE_NOT_IN_SOURCE" in ctx.notes:
            ambiguities.append("The model's reading of the report could not be matched to the farmer's words, so it was ignored.")

        # 4. injection scan (flags only; the real defence is the data-only prompts and schema checks)
        findings = scan_all({"farmer_notes": farm.farmer_notes, "recent_weather": farm.recent_weather,
                             "transcript": transcript})

        # 5. age and conflicts
        today = self.today()
        conflicts: list[str] = []
        form_age = None
        if farm.planting_date:
            if farm.planting_date > today:
                conflicts.append("The planting date in the form is in the future.")
            else:
                form_age = (today - farm.planting_date).days
        voice_age = raw_ctx.crop_age_days if transcript else None
        conflicts += find_conflicts(form_age_days=form_age, voice_age_days=voice_age,
                                    image_symptoms_seen=len(observed), voice_reports_no_symptoms=None)
        has_age_info = bool(farm.planting_date or (farm.growth_stage or "").strip() or raw_ctx.crop_age_days is not None)

        # 6. score in code, 7. escalation rules
        scores = self.vocab.score(observed, raw_ctx.weather_tags)
        evidence = Evidence(
            farm_crop=farm.crop, farmer_language=farm.farmer_language, image_suitability=suitability,
            image_confidence=confidence, crop_seen=crop_seen, symptoms_seen=len(observed),
            cause_scores=tuple(c.score for c in scores), audio_provided=bool(audio), transcript=transcript,
            audio_quality_ok=audio_ok, has_age_info=has_age_info, conflicts=tuple(conflicts),
            injection=tuple(findings))
        reasons = stage_reasons + evaluate(evidence)

        # 8. advisory, only when nothing needs an expert
        advisory, possible = None, []
        if not reasons:
            built = build_advisory(scores, self.reference, self.vocab, farmer_language=farm.farmer_language)
            if built.escalations:
                reasons += built.escalations
            else:
                advisory, possible = built.advisory, built.possible_causes

        # 9. assemble the record
        escalated = bool(reasons)
        status = CaseStatus.ESCALATED if escalated else CaseStatus.PENDING_REVIEW
        now = datetime.now(timezone.utc)
        missing = list(dict.fromkeys(r.needs_from_farmer for r in reasons if r.needs_from_farmer))[:20]
        audio_analysis = None
        if audio:
            audio_analysis = AudioAnalysis(
                transcript=transcript or "", audio_quality_ok=bool(audio_ok),
                crop_age_days=raw_ctx.crop_age_days if transcript else None,
                reported_symptoms=raw_ctx.reported_symptoms, recent_weather=", ".join(raw_ctx.weather_tags) or None,
                practices=raw_ctx.practices, missing_information=[] if has_age_info else ["Crop age or growth stage"],
                ambiguities=ambiguities)
        response = CaseAnalysisResponse(
            case_id=case_id, status=status,
            review_status=ReviewStatus.ESCALATED if escalated else ReviewStatus.PENDING,
            processing_status=ProcessingStatus.FAILED if model_failed else ProcessingStatus.COMPLETED,
            farm=farm, image_analysis=image_analysis, audio_analysis=audio_analysis,
            missing_information=missing, conflicting_evidence=conflicts[:20], possible_causes=possible,
            escalation_required=escalated, escalation_reasons=reasons, proposed_advisory=advisory,
            created_at=now, updated_at=now)
        entry = AuditEntry(at=now, actor_id="system", action="analyzed", from_status=CaseStatus.ANALYZING,
                           to_status=status, advisory_version=advisory.version if advisory else None,
                           correlation_id=correlation_id,
                           detail=f"Analysis finished with {len(reasons)} escalation reason(s).")
        return CaseRecord(analysis=response, advisory_versions=[advisory] if advisory else [], approved=None,
                          audit=[entry], client_request_id=req.client_request_id)


def build_pipeline_analyzer(nexus: NexusClient, usage_path: str | None = None, *, vocab_path=None,
                            reference_path=None, **kw) -> PipelineAnalyzer:
    """Load both data files and wire the analyzer. Fails loudly if the files disagree: the symptom
    vocabulary may only name diseases that exist in the advisory reference."""
    reference = load_reference(reference_path)
    vocab = load_vocabulary(vocab_path, reference_entry_ids=[d.entry_id for d in reference.diseases])
    runner = ModelRunner(nexus, UsageLog(usage_path) if usage_path else UsageLog())
    return PipelineAnalyzer(runner, vocab, reference, **kw)