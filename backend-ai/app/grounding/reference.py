"""Loads and guards the advisory reference (data/advisory_reference.json).

Doses, waiting periods and safety text come ONLY from this file, never from a model.
Rules, taken from the file's own README:
  - an entry that is not VERIFIED is never used to recommend anything;
  - a product with a missing dose or waiting period (or missing PPE) is never recommended;
  - a malformed file stops loading with ReferenceDataError instead of being half-used.
Whether a status is changed to VERIFIED is a human decision; this code never changes it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "advisory_reference.json"

# Team decision: must a product list its own PPE before it can be recommended? The source only
# gives general PPE (gloves, mask, cap) in the safety text, so with True no product passes today.
REQUIRE_PRODUCT_PPE = True

Status = Literal["TEMPLATE", "VERIFIED"]  # any other word (typo, "Verified") is a load error


class ReferenceDataError(Exception):
    """The reference file is missing, unreadable or malformed. Never answer from a broken file."""


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field name must fail loudly


class SourceRef(_M):
    source_id: str
    page_or_section: str | None = None


class Source(_M):
    source_id: str
    title: str
    publisher: str
    edition_or_year: str
    url_or_file: str
    licence_or_usage_note: str
    accessed_on: str
    filled_by: str


class GlobalSafety(_M):
    status: Status
    general_safety_text: str | None = None
    source_ref: SourceRef


class Management(_M):
    cultural_practices: list[str] = []
    recommended_products: list[Any] = []
    recommended_product_ids: list[str] = []


class Disease(_M):
    entry_id: str
    status: Status
    common_name: str
    plantvillage_class: str | None = None
    symptom_description: str | None = None
    favourable_conditions: str | None = None
    management: Management
    source_ref: SourceRef


class Pesticide(_M):
    product_id: str
    active_ingredient_or_product_name: str | None = None
    dose: str | None = None
    dose_unit_and_basis: str | None = None
    application_method: str | None = None
    number_of_sprays_or_interval: str | int | None = None
    waiting_period_days: int | None = None
    ppe: list[str] = []
    other_safety_instructions: list[str] = []
    source_ref: SourceRef


class ReferenceData(_M):
    reference_version: str
    crop: str
    language_of_source: str
    source: Source
    global_safety: GlobalSafety
    diseases: list[Disease]
    pesticides: list[Pesticide]


def _strip_private(obj: Any) -> Any:
    """Drop documentation keys that start with an underscore (_README, _note, ...)."""
    if isinstance(obj, dict):
        return {k: _strip_private(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip_private(v) for v in obj]
    return obj


def _dupes(values: list[str]) -> list[str]:
    return sorted({v for v in values if values.count(v) > 1})


class ReferenceStore:
    def __init__(self, data: ReferenceData):
        self.data = data
        self._diseases = {d.entry_id: d for d in data.diseases}
        self._by_class = {d.plantvillage_class: d for d in data.diseases if d.plantvillage_class}
        self._products = {p.product_id: p for p in data.pesticides}

    # ---- lookups --------------------------------------------------------------------------
    def disease(self, entry_id: str) -> Disease | None:
        return self._diseases.get(entry_id)

    def disease_for_class(self, plantvillage_class: str) -> Disease | None:
        return self._by_class.get(plantvillage_class)

    def product(self, product_id: str) -> Pesticide | None:
        return self._products.get(product_id)

    # ---- safety gates ---------------------------------------------------------------------
    def safety_text(self) -> str | None:
        g = self.data.global_safety
        return g.general_safety_text if g.status == "VERIFIED" and g.general_safety_text else None

    def product_gaps(self, p: Pesticide) -> list[str]:
        gaps = [name for name in ("dose", "dose_unit_and_basis", "application_method")
                if not getattr(p, name)]
        if p.waiting_period_days is None:
            gaps.append("waiting_period_days")
        if REQUIRE_PRODUCT_PPE and not p.ppe:
            gaps.append("ppe")
        return gaps

    def blockers(self, d: Disease) -> list[str]:
        """Reasons nothing may be recommended for this disease. Empty list means it may be used."""
        out = []
        if d.status != "VERIFIED":
            out.append("DISEASE_NOT_VERIFIED")
        if self.safety_text() is None:
            out.append("SAFETY_TEXT_NOT_VERIFIED")
        if not d.management.cultural_practices and not d.management.recommended_product_ids:
            out.append("NO_MANAGEMENT_LISTED")
        return out

    def usable_products(self, d: Disease) -> list[Pesticide]:
        """Products that may be recommended: only for a usable disease, and only if complete."""
        if self.blockers(d):
            return []
        found = (self._products[i] for i in d.management.recommended_product_ids)
        return [p for p in found if not self.product_gaps(p)]


def _check_integrity(data: ReferenceData) -> None:
    problems: list[str] = []
    for label, ids in (("disease entry_id", [d.entry_id for d in data.diseases]),
                       ("product_id", [p.product_id for p in data.pesticides]),
                       ("plantvillage_class", [d.plantvillage_class for d in data.diseases if d.plantvillage_class])):
        problems += [f"duplicate {label}: {v}" for v in _dupes(ids)]
    known = {p.product_id for p in data.pesticides}
    for d in data.diseases:
        problems += [f"{d.entry_id} lists unknown product {i}" for i in d.management.recommended_product_ids if i not in known]
    refs = [data.global_safety.source_ref, *(d.source_ref for d in data.diseases), *(p.source_ref for p in data.pesticides)]
    problems += [f"unknown source_id {r.source_id}" for r in refs if r.source_id != data.source.source_id]
    if problems:
        raise ReferenceDataError("Reference file is inconsistent: " + "; ".join(problems))


def load_reference(path: Path | str | None = None) -> ReferenceStore:
    p = Path(path) if path else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReferenceDataError(f"Reference file not found: {p}")
    except (OSError, ValueError):
        raise ReferenceDataError(f"Reference file could not be read as JSON: {p}")
    if not isinstance(raw, dict):
        raise ReferenceDataError("Reference file must contain a JSON object.")
    raw = _strip_private(raw)
    raw.pop("pesticide_entry_template", None)  # blank form for people; not data
    try:
        data = ReferenceData.model_validate(raw)
    except ValidationError as e:
        where = "; ".join(".".join(str(x) for x in err["loc"]) + ": " + err["msg"] for err in e.errors()[:5])
        raise ReferenceDataError("Reference file does not match the expected structure: " + where)
    _check_integrity(data)
    return ReferenceStore(data)