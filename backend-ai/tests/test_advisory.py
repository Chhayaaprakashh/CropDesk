import json

import pytest

from app.grounding.symptoms import CauseScore, SymptomVocabulary, VocabularyData
from app.pipeline.advisory import AdvisoryReferenceError, ReferenceData, build_advisory, load_reference
from app.schemas.enums import EscalationCode


def make_vocab(status="TEMPLATE"):
    return SymptomVocabulary(VocabularyData.model_validate({
        "vocabulary_version": "t", "status": status, "source_id": "SRC-1", "drafted_by": "t",
        "symptoms": [{"id": "SYM_A", "description": "brown spots with rings", "plant_part": "leaf"},
                     {"id": "SYM_B", "description": "yellow halo", "plant_part": "leaf"}],
        "context_tags": [{"id": "rain", "description": "heavy rain in the last week"}],
        "diseases": [{"entry_id": "TOM-001", "symptom_ids": ["SYM_A", "SYM_B"], "context_tags": ["rain"]}],
    }))


def _entry(entry_id, name, status="VERIFIED", practices=(), products=()):
    return {"entry_id": entry_id, "status": status, "common_name": name, "symptom_description": f"{name} looks like this.",
            "management": {"cultural_practices": list(practices), "recommended_product_ids": list(products)},
            "source_ref": {"source_id": "SRC-1", "page_or_section": "p. 29"}}


def raw_ref():
    return {
        "reference_version": "test", "crop": "tomato",
        "source": {"source_id": "SRC-1", "title": "Test Package of Practices", "publisher": "Test Publisher",
                   "edition_or_year": "2026"},
        "global_safety": {"status": "VERIFIED", "general_safety_text": "GENERAL SAFETY TEXT ONE.",
                          "source_ref": {"source_id": "SRC-1", "page_or_section": "p. 90"}},
        "diseases": [
            _entry("TOM-001", "Early blight", practices=["Rotate nursery beds."], products=["PRD-001", "PRD-002"]),
            _entry("TOM-003", "Septoria"),
            _entry("TOM-004", "Bacterial spot", status="TEMPLATE", practices=["Avoid overhead watering."]),
        ],
        "pesticides": [
            {"product_id": "PRD-001", "active_ingredient_or_product_name": "ProdOne 10% SC", "dose": "200 ml",
             "dose_unit_and_basis": "In 200 L of water per acre", "application_method": "Spray",
             "number_of_sprays_or_interval": None, "waiting_period_days": 6, "ppe": ["gloves"],
             "other_safety_instructions": ["Keep away from water."]},
            {"product_id": "PRD-002", "active_ingredient_or_product_name": "ProdTwo 20% WP", "dose": "1000 g",
             "dose_unit_and_basis": "In 400 L of water per acre", "application_method": "Spray",
             "number_of_sprays_or_interval": None, "waiting_period_days": None, "ppe": [],
             "other_safety_instructions": []},
        ],
    }


def ref(raw=None):
    return ReferenceData.model_validate(raw or raw_ref())


def cause(entry_id, score=0.8):
    return CauseScore(entry_id=entry_id, score=score, matched_symptoms=("SYM_A",), context_matches=("rain",))


def codes(result):
    return [e.code for e in result.escalations]


def test_happy_path():
    r = build_advisory([cause("TOM-001")], ref(), make_vocab())
    adv = r.advisory
    assert adv is not None and r.escalations == []
    assert "Early blight" in adv.text and "not a confirmed diagnosis" in adv.text
    assert "ProdOne 10% SC" in adv.text and "200 ml" in adv.text and "Rotate nursery beds." in adv.text
    assert "GENERAL SAFETY TEXT ONE." in adv.safety_instructions
    assert any("6 days" in s and "gloves" in s for s in adv.safety_instructions)
    assert adv.version == 1 and adv.language == "en" and len(adv.citations) == 2
    pc = r.possible_causes[0]
    assert pc.cause == "Early blight" and pc.citations[0].page_or_section == "p. 29"
    assert "brown spots with rings" in pc.supporting_observations


def test_missing_waiting_period_is_stated_not_invented():
    adv = build_advisory([cause("TOM-001")], ref(), make_vocab()).advisory
    assert any("ProdTwo 20% WP" in s and "not stated" in s for s in adv.safety_instructions)
    assert "waiting period not stated in the reference" in adv.text


def test_unverified_entry_is_refused():
    r = build_advisory([cause("TOM-004")], ref(), make_vocab())
    assert r.advisory is None and r.possible_causes == []
    assert codes(r) == [EscalationCode.NO_APPROVED_REFERENCE]


def test_unknown_entry_is_refused():
    assert codes(build_advisory([cause("TOM-999")], ref(), make_vocab())) == [EscalationCode.NO_APPROVED_REFERENCE]


def test_unverified_global_safety_is_refused():
    raw = raw_ref()
    raw["global_safety"]["status"] = "TEMPLATE"
    r = build_advisory([cause("TOM-001")], ref(raw), make_vocab())
    assert r.advisory is None and codes(r) == [EscalationCode.NO_APPROVED_REFERENCE]


def test_entry_without_usable_content_is_refused():
    r = build_advisory([cause("TOM-003")], ref(), make_vocab())
    assert r.advisory is None and codes(r) == [EscalationCode.NO_APPROVED_REFERENCE]


def test_incomplete_product_is_dropped_and_noted():
    raw = raw_ref()
    raw["pesticides"][1]["dose"] = None
    adv = build_advisory([cause("TOM-001")], ref(raw), make_vocab()).advisory
    assert "ProdTwo" not in adv.text and "ProdOne 10% SC" in adv.text
    assert any("left out" in n for n in adv.unverifiable_notes)


def test_top_cause_refused_means_no_advice_for_weaker_causes():
    r = build_advisory([cause("TOM-004"), cause("TOM-001")], ref(), make_vocab())
    assert r.advisory is None and r.possible_causes == []


def test_lower_cause_refused_is_left_out_with_note():
    r = build_advisory([cause("TOM-001"), cause("TOM-004")], ref(), make_vocab())
    assert r.advisory is not None and len(r.possible_causes) == 1
    assert any("TOM-004" in n for n in r.advisory.unverifiable_notes)


def test_non_english_farmer_gets_translation_note():
    kn = build_advisory([cause("TOM-001")], ref(), make_vocab(), farmer_language="kn").advisory
    en = build_advisory([cause("TOM-001")], ref(), make_vocab(), farmer_language="en").advisory
    assert any("English only" in n for n in kn.unverifiable_notes)
    assert not any("English only" in n for n in en.unverifiable_notes)


def test_draft_vocabulary_is_noted():
    draft = build_advisory([cause("TOM-001")], ref(), make_vocab("TEMPLATE")).advisory
    verified = build_advisory([cause("TOM-001")], ref(), make_vocab("VERIFIED")).advisory
    assert any("draft" in n for n in draft.unverifiable_notes)
    assert not any("draft" in n for n in verified.unverifiable_notes)


def test_long_page_reference_is_trimmed():
    raw = raw_ref()
    raw["diseases"][0]["source_ref"]["page_or_section"] = "x" * 300
    r = build_advisory([cause("TOM-001")], ref(raw), make_vocab())
    assert r.advisory is not None and len(r.possible_causes[0].citations[0].page_or_section) == 100


def test_product_cap_adds_more_options_line():
    adv = build_advisory([cause("TOM-001")], ref(), make_vocab(), max_products=1).advisory
    assert "ProdTwo" not in adv.text and "1 more option(s)" in adv.text


def test_no_causes_escalates():
    r = build_advisory([], ref(), make_vocab())
    assert r.advisory is None and codes(r) == [EscalationCode.NO_APPROVED_REFERENCE]


def test_real_reference_parses_and_unverified_entries_are_refused():
    real = load_reference()
    assert real.diseases
    for d in real.diseases:
        out = build_advisory([cause(d.entry_id)], real, make_vocab())
        if d.status != "VERIFIED" or real.global_safety.status != "VERIFIED":
            assert out.advisory is None


def test_loader_handles_bom_and_rejects_bad_files(tmp_path):
    good = tmp_path / "ref.json"
    good.write_text(json.dumps(raw_ref()), encoding="utf-8-sig")
    assert load_reference(good).crop == "tomato"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(AdvisoryReferenceError):
        load_reference(bad)
    with pytest.raises(AdvisoryReferenceError):
        load_reference(tmp_path / "missing.json")


def test_duplicate_product_ids_are_rejected(tmp_path):
    raw = raw_ref()
    raw["pesticides"].append(dict(raw["pesticides"][0]))
    p = tmp_path / "dup.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(AdvisoryReferenceError):
        load_reference(p)