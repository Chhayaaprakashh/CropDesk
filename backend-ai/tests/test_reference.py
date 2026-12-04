import copy
import json

import pytest

from app.grounding import reference
from app.grounding.reference import ReferenceDataError, load_reference

SRC = {"source_id": "SRC-T", "page_or_section": "p1"}
GOOD_PRODUCT = {
    "product_id": "PRD-T1", "active_ingredient_or_product_name": "TestCide 10% WP", "dose": "100 g",
    "dose_unit_and_basis": "In 200 L of water per acre", "application_method": "Spray",
    "number_of_sprays_or_interval": None, "waiting_period_days": 7, "ppe": ["gloves", "mask"],
    "other_safety_instructions": [], "source_ref": SRC,
}
BASE = {
    "_README": "test fixture, not real advice", "reference_version": "test", "crop": "tomato",
    "language_of_source": "English",
    "source": {"source_id": "SRC-T", "title": "Test", "publisher": "Test", "edition_or_year": "n/a",
               "url_or_file": "n/a", "licence_or_usage_note": "n/a", "accessed_on": "n/a", "filled_by": "n/a"},
    "pesticide_entry_template": {"product_id": "PRD-xx"},
    "global_safety": {"_note": "x", "status": "VERIFIED", "general_safety_text": "Wear gloves.", "source_ref": SRC},
    "diseases": [{
        "entry_id": "TOM-T1", "status": "VERIFIED", "common_name": "Test blight",
        "plantvillage_class": "Tomato___Test", "symptom_description": "spots", "favourable_conditions": "wet",
        "management": {"cultural_practices": ["Remove debris."], "recommended_products": [],
                       "recommended_product_ids": ["PRD-T1"]},
        "source_ref": SRC}],
    "pesticides": [GOOD_PRODUCT],
}


def make(tmp_path, mutate=None):
    data = copy.deepcopy(BASE)
    if mutate:
        mutate(data)
    path = tmp_path / "ref.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_real_reference_file_loads_and_is_well_formed():
    store = load_reference()
    assert store.data.crop == "tomato" and len(store.data.diseases) >= 4 and len(store.data.pesticides) >= 16


def test_real_reference_never_recommends_unverified_entries():
    store = load_reference()
    for d in store.data.diseases:
        if d.status != "VERIFIED":
            assert "DISEASE_NOT_VERIFIED" in store.blockers(d)
            assert store.usable_products(d) == []


def test_complete_verified_product_is_usable(tmp_path):
    store = load_reference(make(tmp_path))
    d = store.disease("TOM-T1")
    assert store.blockers(d) == []
    assert [p.product_id for p in store.usable_products(d)] == ["PRD-T1"]
    assert store.safety_text() == "Wear gloves."


def test_unverified_disease_blocks_everything(tmp_path):
    store = load_reference(make(tmp_path, lambda d: d["diseases"][0].update(status="TEMPLATE")))
    d = store.disease("TOM-T1")
    assert "DISEASE_NOT_VERIFIED" in store.blockers(d) and store.usable_products(d) == []


def test_unverified_safety_text_blocks_and_is_not_returned(tmp_path):
    store = load_reference(make(tmp_path, lambda d: d["global_safety"].update(status="TEMPLATE")))
    assert store.safety_text() is None
    assert "SAFETY_TEXT_NOT_VERIFIED" in store.blockers(store.disease("TOM-T1"))


@pytest.mark.parametrize("field,value,gap", [
    ("waiting_period_days", None, "waiting_period_days"), ("dose", None, "dose"),
    ("dose_unit_and_basis", "", "dose_unit_and_basis"), ("ppe", [], "ppe"),
])
def test_incomplete_product_is_never_recommended(tmp_path, field, value, gap):
    store = load_reference(make(tmp_path, lambda d: d["pesticides"][0].update({field: value})))
    p = store.product("PRD-T1")
    assert gap in store.product_gaps(p)
    assert store.usable_products(store.disease("TOM-T1")) == []


def test_ppe_requirement_is_a_single_switch(tmp_path, monkeypatch):
    path = make(tmp_path, lambda d: d["pesticides"][0].update(ppe=[]))
    monkeypatch.setattr(reference, "REQUIRE_PRODUCT_PPE", False)
    store = load_reference(path)
    assert [p.product_id for p in store.usable_products(store.disease("TOM-T1"))] == ["PRD-T1"]


def test_disease_with_no_management_is_blocked(tmp_path):
    def m(d):
        d["diseases"][0]["management"] = {"cultural_practices": [], "recommended_products": [], "recommended_product_ids": []}
    store = load_reference(make(tmp_path, m))
    assert "NO_MANAGEMENT_LISTED" in store.blockers(store.disease("TOM-T1"))


def test_lookup_by_plantvillage_class(tmp_path):
    store = load_reference(make(tmp_path))
    assert store.disease_for_class("Tomato___Test").entry_id == "TOM-T1"
    assert store.disease_for_class("Tomato___healthy") is None
    assert store.product("PRD-NOPE") is None


@pytest.mark.parametrize("mutate", [
    lambda d: d["diseases"][0].update(status="Verified"),                       # typo in status word
    lambda d: d["pesticides"][0].update(dosee="100 g"),                         # misspelt field
    lambda d: d["diseases"][0]["management"].update(recommended_product_ids=["PRD-NOPE"]),  # dangling id
    lambda d: d["pesticides"].append(copy.deepcopy(GOOD_PRODUCT)),              # duplicate product id
    lambda d: d["diseases"][0]["source_ref"].update(source_id="SRC-OTHER"),     # unknown source
    lambda d: d.pop("global_safety"),                                           # missing section
])
def test_malformed_reference_fails_loudly(tmp_path, mutate):
    with pytest.raises(ReferenceDataError):
        load_reference(make(tmp_path, mutate))


def test_missing_or_broken_file_fails_loudly(tmp_path):
    with pytest.raises(ReferenceDataError):
        load_reference(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ReferenceDataError):
        load_reference(bad)