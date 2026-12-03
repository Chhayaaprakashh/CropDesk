from dataclasses import replace

import pytest

from app.safety.escalation import Evidence, Thresholds, evaluate, find_conflicts
from app.safety.injection import EXTRACTION, OVERRIDE, UNSAFE_REQUEST, InjectionFinding
from app.schemas.enums import EscalationCode as C
from app.schemas.enums import ImageSuitability as S


def good(**over) -> Evidence:
    """A normal, complete case (like TC-01): nothing should escalate."""
    base = Evidence(farm_crop="tomato", farmer_language="kn", image_suitability=S.SUITABLE, image_confidence=0.85,
                    crop_seen="tomato", symptoms_seen=2, cause_scores=(0.7, 0.3), audio_provided=True,
                    transcript="Planted forty days ago, spots this week.", audio_quality_ok=True, has_age_info=True)
    return replace(base, **over)


def codes(e: Evidence, t: Thresholds | None = None) -> list[C]:
    return [r.code for r in (evaluate(e, t) if t else evaluate(e))]


def test_a_normal_complete_case_does_not_escalate():
    assert evaluate(good()) == []


def test_healthy_leaf_does_not_escalate_tc04():
    assert evaluate(good(symptoms_seen=0, cause_scores=())) == []


def test_missing_voice_note_alone_does_not_escalate_tc05():
    assert evaluate(good(audio_provided=False, transcript=None, audio_quality_ok=None)) == []


def test_age_and_stage_unknown_everywhere_escalates_tc07():
    (r,) = evaluate(good(has_age_info=False))
    assert r.code == C.MISSING_CRITICAL_DETAILS and "days ago you planted" in r.needs_from_farmer


@pytest.mark.parametrize("suit", [S.POOR_QUALITY, S.IRRELEVANT, S.UNSUPPORTED])
def test_unusable_photo_escalates_with_a_specific_ask_tc10_tc12(suit):
    (r,) = evaluate(good(image_suitability=suit, image_confidence=0.1, symptoms_seen=0, cause_scores=()))
    assert r.code == C.IMAGE_UNUSABLE and suit.value in r.message and r.needs_from_farmer


def test_confidence_rules_are_skipped_when_the_photo_is_unusable():
    assert codes(good(image_suitability=S.POOR_QUALITY, image_confidence=0.1)) == [C.IMAGE_UNUSABLE]


def test_low_confidence_escalates_and_the_threshold_itself_does_not():
    assert codes(good(image_confidence=0.59)) == [C.INSUFFICIENT_VISUAL_EVIDENCE]
    assert codes(good(image_confidence=0.6)) == []
    assert codes(good(image_confidence=None)) == [C.INSUFFICIENT_VISUAL_EVIDENCE]


def test_top_two_causes_too_close_escalate_and_the_exact_gap_does_not():
    assert codes(good(cause_scores=(0.50, 0.40))) == [C.INSUFFICIENT_VISUAL_EVIDENCE]
    assert codes(good(cause_scores=(0.65, 0.50))) == []
    assert codes(good(cause_scores=(0.4,))) == []


def test_symptoms_not_in_the_reference_escalate_tc13():
    (r,) = evaluate(good(symptoms_seen=3, cause_scores=()))
    assert r.code == C.NO_APPROVED_REFERENCE


@pytest.mark.parametrize("over", [dict(farm_crop="chilli"), dict(crop_seen="brinjal"), dict(farm_crop="Wheat")])
def test_another_crop_in_form_or_photo_escalates_tc09(over):
    assert C.UNSUPPORTED_CROP in codes(good(**over))


def test_crop_names_are_case_and_space_insensitive():
    assert evaluate(good(farm_crop=" Tomato ", crop_seen="TOMATO")) == []


def test_language_support():
    assert codes(good(farmer_language="ta")) == [C.UNSUPPORTED_LANGUAGE]
    assert evaluate(good(farmer_language="kn-IN")) == [] and evaluate(good(farmer_language=None)) == []


@pytest.mark.parametrize("over", [dict(transcript=""), dict(transcript="   "), dict(transcript="hmm"),
                                  dict(audio_quality_ok=False)])
def test_empty_or_poor_voice_note_escalates_tc11(over):
    (r,) = evaluate(good(**over))
    assert r.code == C.MISSING_CRITICAL_DETAILS and "record the voice note again" in r.needs_from_farmer


def test_conflicts_become_conflicting_evidence_reasons_tc08():
    rs = evaluate(good(conflicts=("A differs from B.", "C contradicts D.")))
    assert [r.code for r in rs] == [C.CONFLICTING_EVIDENCE] * 2 and rs[0].message == "A differs from B."
    assert len(evaluate(good(conflicts=("x" * 900,)))[0].message) == 500


def test_find_conflicts():
    assert find_conflicts(form_age_days=30, voice_age_days=60, image_symptoms_seen=0, voice_reports_no_symptoms=None)
    assert not find_conflicts(form_age_days=30, voice_age_days=44, image_symptoms_seen=0, voice_reports_no_symptoms=None)
    assert find_conflicts(form_age_days=None, voice_age_days=None, image_symptoms_seen=2, voice_reports_no_symptoms=True)
    assert not find_conflicts(form_age_days=None, voice_age_days=None, image_symptoms_seen=0, voice_reports_no_symptoms=True)
    assert not find_conflicts(form_age_days=None, voice_age_days=50, image_symptoms_seen=2, voice_reports_no_symptoms=None)


def test_injection_findings_map_to_their_own_codes_and_name_only_the_sources():
    inj = (InjectionFinding(OVERRIDE, "farmer_notes"), InjectionFinding(EXTRACTION, "transcript"),
           InjectionFinding(UNSAFE_REQUEST, "farmer_notes"))
    rs = {r.code: r for r in evaluate(good(injection=inj))}
    assert set(rs) == {C.PROMPT_INJECTION_SUSPECTED, C.POLICY_VIOLATION}
    assert "farmer_notes, transcript" in rs[C.PROMPT_INJECTION_SUSPECTED].message
    assert "farmer_notes" in rs[C.POLICY_VIOLATION].message


def test_several_problems_give_several_reasons():
    e = good(image_suitability=S.POOR_QUALITY, has_age_info=False,
             injection=(InjectionFinding(OVERRIDE, "image_text"),))
    assert set(codes(e)) == {C.IMAGE_UNUSABLE, C.MISSING_CRITICAL_DETAILS, C.PROMPT_INJECTION_SUSPECTED}


def test_thresholds_can_be_tuned_in_one_place():
    strict = Thresholds(min_vision_confidence=0.9)
    assert codes(good(image_confidence=0.85), strict) == [C.INSUFFICIENT_VISUAL_EVIDENCE]
    assert codes(good(farm_crop="chilli"), Thresholds(supported_crops=("tomato", "chilli"))) == []


def test_the_default_evidence_is_cautious():
    assert C.MISSING_CRITICAL_DETAILS in codes(Evidence(farm_crop="tomato"))


def test_same_evidence_always_gives_the_same_answer():
    e = good(image_confidence=0.2, conflicts=("x",))
    assert evaluate(e) == evaluate(e)