"""Fixed symptom vocabulary and code-based scoring of possible causes.

The vision step may only report symptom IDs from this vocabulary (never free text, never a disease
name). Code then scores each reference disease from those IDs, so ranking is deterministic and testable.

Score for a disease = sum(weight * confidence over its symptoms that were seen) / sum(weight over all of
its symptoms), where weight = 1 / (number of diseases that list the symptom). A symptom shared by
several diseases (a yellow halo) therefore counts for less than a distinctive one (concentric rings).
The weights come mechanically from the vocabulary file, not from guesses. The score is a relative
ranking, NOT a probability and NOT calibrated. Weather tags are returned as supporting evidence only;
they never change a score.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal, Mapping

from pydantic import BaseModel, ConfigDict, ValidationError

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "symptom_vocabulary.json"


class VocabularyError(Exception):
    """The vocabulary file is missing, malformed or inconsistent. Never score from a broken file."""


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Symptom(_M):
    id: str
    description: str
    plant_part: Literal["leaf", "stem", "fruit", "whole_plant"]


class ContextTag(_M):
    id: str
    description: str


class DiseaseSymptoms(_M):
    entry_id: str
    symptom_ids: list[str]
    context_tags: list[str] = []


class VocabularyData(_M):
    vocabulary_version: str
    status: Literal["TEMPLATE", "VERIFIED"]  # changed to VERIFIED only by a person, never by code
    source_id: str
    drafted_by: str
    symptoms: list[Symptom]
    context_tags: list[ContextTag]
    diseases: list[DiseaseSymptoms]


@dataclass(frozen=True)
class CauseScore:
    entry_id: str
    score: float                            # relative ranking in 0..1, not calibrated
    matched_symptoms: tuple[str, ...]
    context_matches: tuple[str, ...]        # supporting evidence only; does not change the score


def _dupes(values: list[str]) -> list[str]:
    return sorted({v for v in values if values.count(v) > 1})


class SymptomVocabulary:
    def __init__(self, data: VocabularyData):
        self.data = data
        self._symptoms = {s.id: s for s in data.symptoms}
        self._diseases = {d.entry_id: d for d in data.diseases}
        counts: dict[str, int] = {}
        for d in data.diseases:
            for sid in set(d.symptom_ids):
                counts[sid] = counts.get(sid, 0) + 1
        self._weight = {sid: 1.0 / n for sid, n in counts.items()}

    @property
    def verified(self) -> bool:
        return self.data.status == "VERIFIED"

    def symptom_ids(self) -> list[str]:
        return [s.id for s in self.data.symptoms]

    def describe(self, symptom_id: str) -> str | None:
        s = self._symptoms.get(symptom_id)
        return s.description if s else None

    def weight(self, symptom_id: str) -> float:
        return self._weight.get(symptom_id, 0.0)

    def unknown_ids(self, ids: Iterable[str]) -> list[str]:
        return sorted({i for i in ids if i not in self._symptoms})

    def score(self, observed: Mapping[str, float] | Iterable[tuple[str, float]],
              context: Iterable[str] = ()) -> list[CauseScore]:
        """Rank reference diseases by the symptoms seen. Unknown IDs are ignored (see unknown_ids)."""
        pairs = observed.items() if isinstance(observed, Mapping) else observed
        seen: dict[str, float] = {}
        for sid, conf in pairs:
            if sid in self._symptoms:
                c = 0.0 if (conf is None or math.isnan(conf)) else min(1.0, max(0.0, float(conf)))
                seen[sid] = max(seen.get(sid, 0.0), c)
        tags = set(context)
        out = []
        for d in self.data.diseases:
            ids = list(dict.fromkeys(d.symptom_ids))
            total = sum(self._weight[s] for s in ids)
            got = sum(self._weight[s] * seen[s] for s in ids if s in seen)
            if got > 0 and total > 0:
                out.append(CauseScore(
                    entry_id=d.entry_id, score=round(got / total, 4),
                    matched_symptoms=tuple(s for s in ids if seen.get(s, 0) > 0),
                    context_matches=tuple(t for t in d.context_tags if t in tags)))
        return sorted(out, key=lambda c: (-c.score, c.entry_id))


def _strip_private(obj):
    if isinstance(obj, dict):
        return {k: _strip_private(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip_private(v) for v in obj]
    return obj


def _check(data: VocabularyData, reference_entry_ids: Iterable[str] | None) -> None:
    problems = []
    problems += [f"duplicate symptom id: {v}" for v in _dupes([s.id for s in data.symptoms])]
    problems += [f"duplicate context tag: {v}" for v in _dupes([t.id for t in data.context_tags])]
    problems += [f"duplicate disease entry: {v}" for v in _dupes([d.entry_id for d in data.diseases])]
    sids, tids = {s.id for s in data.symptoms}, {t.id for t in data.context_tags}
    used: set[str] = set()
    for d in data.diseases:
        if not d.symptom_ids:
            problems.append(f"{d.entry_id} lists no symptoms")
        problems += [f"{d.entry_id} uses unknown symptom {i}" for i in d.symptom_ids if i not in sids]
        problems += [f"{d.entry_id} uses unknown context tag {i}" for i in d.context_tags if i not in tids]
        used.update(d.symptom_ids)
    problems += [f"symptom {i} is not linked to any disease" for i in sorted(sids - used)]
    if reference_entry_ids is not None:
        known = set(reference_entry_ids)
        problems += [f"{d.entry_id} is not an entry in the reference" for d in data.diseases if d.entry_id not in known]
    if problems:
        raise VocabularyError("Symptom vocabulary is inconsistent: " + "; ".join(problems))


def load_vocabulary(path: Path | str | None = None, reference_entry_ids: Iterable[str] | None = None) -> SymptomVocabulary:
    p = Path(path) if path else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise VocabularyError(f"Symptom vocabulary not found: {p}")
    except (OSError, ValueError):
        raise VocabularyError(f"Symptom vocabulary could not be read as JSON: {p}")
    if not isinstance(raw, dict):
        raise VocabularyError("Symptom vocabulary must contain a JSON object.")
    try:
        data = VocabularyData.model_validate(_strip_private(raw))
    except ValidationError as e:
        where = "; ".join(".".join(str(x) for x in err["loc"]) + ": " + err["msg"] for err in e.errors()[:5])
        raise VocabularyError("Symptom vocabulary does not match the expected structure: " + where)
    _check(data, None if reference_entry_ids is None else list(reference_entry_ids))
    return SymptomVocabulary(data)