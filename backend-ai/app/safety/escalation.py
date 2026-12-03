"""Escalation rules: when must a case go to an expert instead of getting an auto-drafted advisory?

Everything here is plain code, never a model decision. evaluate() is a pure function: the same
Evidence always gives the same reasons, so every rule is unit-tested. Reason messages are fixed
templates and never contain farmer text, transcript text or model output.

The numbers in Thresholds are PLACEHOLDERS, not calibrated values. Tune them in this one place
using the 15 test cases (eval/test_cases.md); model confidence is self-reported and not calibrated.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.safety.injection import EXTRACTION, OVERRIDE, UNSAFE_REQUEST, InjectionFinding
from app.schemas.enums import EscalationCode, ImageSuitability
from app.schemas.v1 import EscalationReason


@dataclass(frozen=True)
class Thresholds:
    min_vision_confidence: float = 0.6   # placeholder
    min_top2_gap: float = 0.15           # placeholder: best cause must beat the runner-up by this much
    min_transcript_chars: int = 10       # placeholder: shorter than this counts as no usable transcript
    age_conflict_days: int = 14          # placeholder: form vs voice-note crop age may differ by this much
    supported_crops: tuple[str, ...] = ("tomato",)
    supported_languages: tuple[str, ...] = ("en", "hi", "kn")


DEFAULT_THRESHOLDS = Thresholds()


@dataclass(frozen=True)
class Evidence:
    """Everything the rules look at, already extracted. Defaults are the cautious ones."""
    farm_crop: str
    farmer_language: str | None = None
    image_suitability: ImageSuitability | None = None  # None = not assessed; a model failure is reported elsewhere
    image_confidence: float | None = None              # model-reported, not calibrated
    crop_seen: str | None = None                       # crop the vision step recognised, if any
    symptoms_seen: int = 0
    cause_scores: tuple[float, ...] = ()               # best first, only reference causes with score > 0
    audio_provided: bool = False
    transcript: str | None = None
    audio_quality_ok: bool | None = None
    has_age_info: bool = False                         # planting date, age in days or stage, from form or voice
    conflicts: tuple[str, ...] = ()                    # from find_conflicts()
    injection: tuple[InjectionFinding, ...] = ()


_IMAGE_ASK = {
    ImageSuitability.POOR_QUALITY: "Please send a clear, close-up, well-lit photo of the affected leaf.",
    ImageSuitability.IRRELEVANT: "The photo does not appear to show a tomato plant. Please send a photo of the affected leaf.",
    ImageSuitability.UNSUPPORTED: "The photo could not be used. Please send a JPEG or PNG photo of the affected leaf.",
}


def _reason(code: EscalationCode, message: str, ask: str | None = None) -> EscalationReason:
    return EscalationReason(code=code, message=message[:500], needs_from_farmer=ask)


def find_conflicts(*, form_age_days: int | None, voice_age_days: int | None, image_symptoms_seen: int,
                   voice_reports_no_symptoms: bool | None,
                   tolerance_days: int = DEFAULT_THRESHOLDS.age_conflict_days) -> list[str]:
    """Contradictions between the form, the voice note and the photo, as fixed-wording sentences."""
    out = []
    if form_age_days is not None and voice_age_days is not None and abs(form_age_days - voice_age_days) > tolerance_days:
        out.append(f"Crop age in the form ({form_age_days} days) differs from the voice note ({voice_age_days} days).")
    if voice_reports_no_symptoms and image_symptoms_seen > 0:
        out.append("The voice note says there are no symptoms, but the photo shows symptoms.")
    return out


def evaluate(e: Evidence, t: Thresholds = DEFAULT_THRESHOLDS) -> list[EscalationReason]:
    """Return every reason this case needs an expert. An empty list means no escalation is required."""
    out: list[EscalationReason] = []

    seen = (e.crop_seen or "").strip().casefold()
    if e.farm_crop.strip().casefold() not in t.supported_crops or (seen and seen not in t.supported_crops):
        out.append(_reason(EscalationCode.UNSUPPORTED_CROP,
                           "The crop in the form or the photo is not one this service supports.",
                           "This service currently supports tomato only. Please send a photo of a tomato plant."))

    if e.farmer_language and e.farmer_language.split("-")[0].casefold() not in t.supported_languages:
        out.append(_reason(EscalationCode.UNSUPPORTED_LANGUAGE, "The farmer's language is not supported."))

    if e.image_suitability is not None and e.image_suitability != ImageSuitability.SUITABLE:
        out.append(_reason(EscalationCode.IMAGE_UNUSABLE,
                           f"The photo cannot be analysed ({e.image_suitability.value}).",
                           _IMAGE_ASK[e.image_suitability]))
    elif e.image_suitability == ImageSuitability.SUITABLE:
        if e.image_confidence is None:
            out.append(_reason(EscalationCode.INSUFFICIENT_VISUAL_EVIDENCE,
                               "The vision step reported no confidence value, so the reading cannot be trusted."))
        elif e.image_confidence < t.min_vision_confidence:
            out.append(_reason(EscalationCode.INSUFFICIENT_VISUAL_EVIDENCE,
                               f"Vision confidence {e.image_confidence:.2f} is below the {t.min_vision_confidence:.2f} "
                               "threshold (model-reported, not calibrated)."))
        if e.symptoms_seen > 0 and not e.cause_scores:
            out.append(_reason(EscalationCode.NO_APPROVED_REFERENCE,
                               "Symptoms were seen but no entry in the approved reference matches them."))
        if len(e.cause_scores) >= 2 and (e.cause_scores[0] - e.cause_scores[1]) < t.min_top2_gap:
            out.append(_reason(EscalationCode.INSUFFICIENT_VISUAL_EVIDENCE,
                               "The top two possible causes score too close together to tell apart."))

    if e.audio_provided:
        text = (e.transcript or "").strip()
        if len(text) < t.min_transcript_chars or e.audio_quality_ok is False:
            out.append(_reason(EscalationCode.MISSING_CRITICAL_DETAILS,
                               "The voice note is empty or could not be understood reliably.",
                               "Please record the voice note again, in a quiet place."))

    if not e.has_age_info:
        out.append(_reason(EscalationCode.MISSING_CRITICAL_DETAILS,
                           "Crop age or growth stage is not known from the form or the voice note.",
                           "Please tell us how many days ago you planted, or the crop stage "
                           "(vegetative, flowering or fruiting)."))

    out += [_reason(EscalationCode.CONFLICTING_EVIDENCE, c) for c in e.conflicts]

    attack = sorted({f.source for f in e.injection if f.category in (OVERRIDE, EXTRACTION)})
    if attack:
        out.append(_reason(EscalationCode.PROMPT_INJECTION_SUSPECTED,
                           "Instruction-like text was found in: " + ", ".join(attack) + ". It was ignored."))
    unsafe = sorted({f.source for f in e.injection if f.category == UNSAFE_REQUEST})
    if unsafe:
        out.append(_reason(EscalationCode.POLICY_VIOLATION,
                           "A request for off-reference or safety-free advice was found in: " + ", ".join(unsafe)
                           + ". Only reference-based advice can be given."))
    return out