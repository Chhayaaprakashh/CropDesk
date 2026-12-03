import copy
import json
from pathlib import Path

import pytest

from app.grounding.symptoms import DEFAULT_PATH, VocabularyError, load_vocabulary
from app.safety.escalation import Evidence, evaluate
from app.schemas.enums import EscalationCode as C
from app.schemas.enums import ImageSuitability as S

REFERENCE = Path(__file__).resolve().parents[2] / "data" / "advisory_reference.json"
REF_IDS = [d["entry_id"] for d in json.loads(REFERENCE.read_text(encoding="utf-8"))["diseases"]]

BASE = {
    "_README": "fixture", "vocabulary_version": "t", "status": "VERIFIED", "source_id": "SRC-T", "drafted_by": "t",
    "symptoms": [{"id": "A", "description": "a", "plant_part": "leaf"}, {"id": "B", "description": "b", "plant_part": "leaf"},
                 {"id": "SHARED", "description": "s", "plant_part": "leaf"}],
    "context_tags": [{"id": "rain", "description": "r"}],
    "diseases": [{"entry_id": "D1", "symptom_ids": ["A", "SHARED"], "context_tags": ["rain"]},
                 {"entry_id": "D2", "symptom_ids": ["B", "SHARED"], "context_tags": []}],
}


def make(tmp_path, mutate=None):
    data = copy.deepcopy(BASE)
    if mutate:
        mutate(data)
    p = tmp_path / "v.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


# ---- the real draft vocabulary ----------------------------------------------------------------
def test_real_vocabulary_loads_and_matches_the_reference_entries():
    v = load_vocabulary(DEFAULT_PATH, REF_IDS)
    assert len(v.symptom_ids()) >= 16 and {d.entry_id for d in v.data.diseases} == {"TOM-001", "TOM-003", "TOM-004", "TOM-005"}


def test_real_vocabulary_is_never_treated_as_verified_unless_a_person_marked_it():
    v = load_vocabulary(DEFAULT_PATH)
    assert v.verified == (v.data.status == "VERIFIED")


@pytest.mark.parametrize("seen,expected", [
    ({"SYM_LESION_CONCENTRIC_RINGS": 0.9, "SYM_LESION_BLACK_SMALL": 0.8}, "TOM-001"),
    ({"SYM_SPOT_GREY_CENTRE_DARK_MARGIN": 0.9, "SYM_LOWER_LEAVES_FIRST": 0.7}, "TOM-003"),
    ({"SYM_SPOT_BROWN_WATER_SOAKED": 0.9, "SYM_FRUIT_RAISED_SCABBY": 0.6}, "TOM-004"),
    ({"SYM_LEAF_CURL_DOWNWARD": 0.9, "SYM_STUNTING": 0.8}, "TOM-005"),
])
def test_distinctive_symptoms_rank_their_disease_first(seen, expected):
    ranked = load_vocabulary(DEFAULT_PATH).score(seen)
    assert ranked[0].entry_id == expected


def test_a_symptom_shared_by_two_diseases_cannot_pick_a_winner_and_escalation_notices():
    ranked = load_vocabulary(DEFAULT_PATH).score({"SYM_YELLOW_HALO": 0.9})
    assert {c.entry_id for c in ranked} == {"TOM-001", "TOM-004"}
    scores = tuple(c.score for c in ranked)
    e = Evidence(farm_crop="tomato", image_suitability=S.SUITABLE, image_confidence=0.9, symptoms_seen=1,
                 cause_scores=scores, has_age_info=True)
    assert C.INSUFFICIENT_VISUAL_EVIDENCE in [r.code for r in evaluate(e)]


# ---- scoring rules, on a tiny fixture --------------------------------------------------------
def test_scores_are_weighted_by_how_distinctive_a_symptom_is(tmp_path):
    v = load_vocabulary(make(tmp_path))
    assert v.weight("A") == 1.0 and v.weight("SHARED") == 0.5
    ranked = v.score({"A": 1.0, "SHARED": 1.0})
    assert [(c.entry_id, c.score) for c in ranked] == [("D1", 1.0), ("D2", 0.3333)]


def test_confidence_scales_the_score_is_clipped_and_duplicates_take_the_maximum(tmp_path):
    v = load_vocabulary(make(tmp_path))
    assert v.score({"A": 0.5})[0].score == 0.3333
    assert v.score({"A": 7.0})[0].score == v.score({"A": 1.0})[0].score
    assert v.score({"A": -3}) == []
    assert v.score([("A", 0.2), ("A", 0.8)])[0].score == v.score({"A": 0.8})[0].score
    assert v.score({"A": float("nan")}) == []


def test_unknown_ids_are_ignored_and_reported(tmp_path):
    v = load_vocabulary(make(tmp_path))
    assert v.score({"MADE_UP": 1.0}) == [] and v.unknown_ids(["A", "MADE_UP", "ZZZ"]) == ["MADE_UP", "ZZZ"]
    assert v.score({"A": 1.0, "MADE_UP": 1.0})[0].matched_symptoms == ("A",)


def test_nothing_seen_gives_no_causes(tmp_path):
    assert load_vocabulary(make(tmp_path)).score({}) == []


def test_weather_is_evidence_only_and_never_changes_a_score(tmp_path):
    v = load_vocabulary(make(tmp_path))
    plain, rainy = v.score({"A": 1.0}), v.score({"A": 1.0}, context=["rain", "unknown_tag"])
    assert plain[0].score == rainy[0].score and plain[0].context_matches == () and rainy[0].context_matches == ("rain",)


def test_ties_are_ordered_by_entry_id_so_results_are_deterministic(tmp_path):
    v = load_vocabulary(make(tmp_path))
    assert [c.entry_id for c in v.score({"SHARED": 1.0})] == ["D1", "D2"]
    assert v.score({"A": 1.0, "B": 1.0}) == v.score({"B": 1.0, "A": 1.0})


# ---- loading must fail loudly ----------------------------------------------------------------
@pytest.mark.parametrize("mutate", [
    lambda d: d.update(status="Verified"),                                     # typo in status word
    lambda d: d["symptoms"].append(dict(d["symptoms"][0])),                    # duplicate symptom id
    lambda d: d["diseases"][0]["symptom_ids"].append("NOPE"),                  # unknown symptom
    lambda d: d["diseases"][0]["context_tags"].append("snow"),                 # unknown tag
    lambda d: d["symptoms"].append({"id": "LONELY", "description": "x", "plant_part": "leaf"}),  # orphan
    lambda d: d["diseases"][0].update(symptom_ids=[]),                         # disease without symptoms
    lambda d: d["symptoms"][0].update(plant_part="root"),                      # bad plant part
    lambda d: d.pop("diseases"),                                               # missing section
    lambda d: d["symptoms"][0].update(extra="x"),                              # misspelt or extra field
])
def test_a_malformed_vocabulary_fails_loudly(tmp_path, mutate):
    with pytest.raises(VocabularyError):
        load_vocabulary(make(tmp_path, mutate))


def test_a_disease_missing_from_the_reference_fails_loudly(tmp_path):
    with pytest.raises(VocabularyError):
        load_vocabulary(make(tmp_path), reference_entry_ids=["D1"])  # D2 is not in the reference


def test_missing_or_broken_files_fail_loudly(tmp_path):
    with pytest.raises(VocabularyError):
        load_vocabulary(tmp_path / "nope.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    with pytest.raises(VocabularyError):
        load_vocabulary(bad)