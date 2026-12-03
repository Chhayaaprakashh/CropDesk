"""Advisory builder (task 5): turns ranked causes into a proposed advisory. Pure code, no model.

Doses, products, waiting periods and safety text are copied word for word from the approved reference.
Nothing is generated or translated. An entry that is not VERIFIED, or that has nothing usable in it, is
refused and the case escalates instead of getting a draft. Missing details (for example a waiting period
the source does not give) are stated as "not stated", never guessed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.grounding.symptoms import CauseScore, SymptomVocabulary
from app.schemas.enums import EscalationCode
from app.schemas.v1 import EscalationReason, PossibleCause, ProposedAdvisory, ReferenceCitation

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "advisory_reference.json"
MAX_TEXT_CHARS = 6000       # ProposedAdvisory.text limit
MAX_SAFETY_ITEMS = 20       # ProposedAdvisory.safety_instructions limit
Status = Literal["TEMPLATE", "VERIFIED"]
Loose = int | float | str | None


class AdvisoryReferenceError(Exception):
    """The reference file is missing, malformed or inconsistent. Never draft advice from a broken file."""


class _R(BaseModel):
    model_config = ConfigDict(extra="ignore")   # the file also carries _README / _note keys


class SourceRef(_R):
    source_id: str
    page_or_section: str | None = None


class Source(_R):
    source_id: str
    title: str
    publisher: str | None = None
    edition_or_year: str | None = None


class Pesticide(_R):
    product_id: str
    active_ingredient_or_product_name: str | None = None
    dose: str | None = None
    dose_unit_and_basis: str | None = None
    application_method: str | None = None
    number_of_sprays_or_interval: Loose = None
    waiting_period_days: Loose = None
    ppe: list[str] = Field(default_factory=list)
    other_safety_instructions: list[str] = Field(default_factory=list)
    status: Status | None = None    # None = covered by the disease entry's status


class Management(_R):
    cultural_practices: list[str] = Field(default_factory=list)
    recommended_product_ids: list[str] = Field(default_factory=list)


class Disease(_R):
    entry_id: str
    status: Status
    common_name: str
    symptom_description: str = ""
    management: Management = Field(default_factory=Management)
    source_ref: SourceRef


class GlobalSafety(_R):
    status: Status
    general_safety_text: str
    source_ref: SourceRef


class ReferenceData(_R):
    reference_version: str
    crop: str
    source: Source
    global_safety: GlobalSafety
    diseases: list[Disease]
    pesticides: list[Pesticide]


def load_reference(path: Path | str | None = None) -> ReferenceData:
    p = Path(path) if path else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise AdvisoryReferenceError(f"Advisory reference not found: {p}")
    except (OSError, ValueError):
        raise AdvisoryReferenceError(f"Advisory reference could not be read as JSON: {p}")
    try:
        data = ReferenceData.model_validate(raw)
    except ValidationError as e:
        where = "; ".join(".".join(str(x) for x in err["loc"]) + ": " + err["msg"] for err in e.errors()[:5])
        raise AdvisoryReferenceError("Advisory reference does not match the expected structure: " + where)
    for label, ids in (("entry_id", [d.entry_id for d in data.diseases]),
                       ("product_id", [x.product_id for x in data.pesticides])):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise AdvisoryReferenceError(f"Duplicate {label} in the advisory reference: {', '.join(dupes)}")
    return data


@dataclass
class AdvisoryResult:
    possible_causes: list[PossibleCause] = field(default_factory=list)
    advisory: ProposedAdvisory | None = None
    escalations: list[EscalationReason] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _reason(code: EscalationCode, message: str) -> EscalationReason:
    return EscalationReason(code=code, message=message[:500])


def _refuse(message: str, code: EscalationCode = EscalationCode.NO_APPROVED_REFERENCE) -> AdvisoryResult:
    return AdvisoryResult(escalations=[_reason(code, message)])


def _cut(text: str | None, n: int) -> str | None:
    t = (text or "").strip()
    return t[:n] if t else None


def _cite(ref: ReferenceData, key: str, page: str | None, passage: str | None) -> ReferenceCitation:
    return ReferenceCitation(
        reference_id=f"{ref.source.source_id}:{key}"[:100],
        document_title=_cut(ref.source.title, 200) or "Reference",
        publisher=_cut(ref.source.publisher, 200),
        version_or_date=_cut(ref.source.edition_or_year, 100),
        page_or_section=_cut(page, 100),
        passage=_cut(passage, 4000) or "See the cited section of the reference.")


def _check_entry(entry: Disease | None, products_by_id: dict[str, Pesticide]):
    """Return (problem or None, cultural practices, usable products, notes)."""
    if entry is None:
        return _reason(EscalationCode.NO_APPROVED_REFERENCE,
                       "The reference has no entry for this possible cause."), [], [], []
    if entry.status != "VERIFIED":
        return _reason(EscalationCode.NO_APPROVED_REFERENCE,
                       "The reference entry for this possible cause is not verified yet, so no advice is drafted."), [], [], []
    if not (entry.source_ref.page_or_section or "").strip():
        return _reason(EscalationCode.INVALID_CITATION,
                       "The reference entry has no page or section, so it cannot be cited."), [], [], []
    products, dropped = [], 0
    for pid in entry.management.recommended_product_ids:
        p = products_by_id.get(pid)
        if (p is None or (p.status is not None and p.status != "VERIFIED")
                or not (p.active_ingredient_or_product_name and p.dose and p.dose_unit_and_basis)):
            dropped += 1
            continue
        products.append(p)
    notes = []
    if dropped:
        notes.append(f"{dropped} product(s) listed for {entry.common_name} were left out because their "
                     "reference record is missing, incomplete or not verified.")
    practices = [c.strip() for c in entry.management.cultural_practices if c.strip()]
    if not products and not practices:
        return _reason(EscalationCode.NO_APPROVED_REFERENCE,
                       "The reference entry has no usable practices or products for this possible cause."), [], [], notes
    return None, practices, products, notes


def _product_line(p: Pesticide) -> str:
    wait = (f"waiting period {p.waiting_period_days} days" if p.waiting_period_days is not None
            else "waiting period not stated in the reference")
    interval = p.number_of_sprays_or_interval
    return (f"- {p.active_ingredient_or_product_name}: {p.dose} ({p.dose_unit_and_basis}); "
            f"{p.application_method or 'application method not stated'}; "
            f"{interval if interval is not None else 'number of sprays or interval not stated'}; {wait}.")


def _product_safety(p: Pesticide) -> str:
    wait = (f"waiting period {p.waiting_period_days} days" if p.waiting_period_days is not None
            else "waiting period not stated in the reference (check the product label)")
    parts = [wait]
    if p.ppe:
        parts.append("protective equipment: " + ", ".join(p.ppe))
    parts += [s.strip() for s in p.other_safety_instructions if s.strip()]
    return f"{p.active_ingredient_or_product_name}: " + "; ".join(parts) + "."


def _compose(used, cap: int) -> str:
    lines: list[str] = []
    for n, (_cs, entry, practices, products) in enumerate(used, 1):
        lines.append(f"Possible cause {n}: {entry.common_name}. This is a possibility based on the photo and "
                     "the farmer's report, not a confirmed diagnosis.")
        if practices:
            lines.append("Cultural practices from the reference:")
            lines += [f"- {p}" for p in practices]
        if products:
            lines.append("Spray options listed in the reference (use only as the label and the safety "
                         "instructions allow):")
            shown = products[:cap]
            lines += [_product_line(p) for p in shown]
            if len(products) > len(shown):
                lines.append(f"- {len(products) - len(shown)} more option(s) are listed in the reference; "
                             "the extension officer can add them.")
        lines.append("")
    lines.append("Follow the product label and the safety instructions that come with this advice.")
    return "\n".join(lines).strip()


def _safety(ref: ReferenceData, used, cap: int) -> list[str]:
    out = [ref.global_safety.general_safety_text.strip()]
    seen: set[str] = set()
    for _cs, _entry, _practices, products in used:
        for p in products[:cap]:
            if p.product_id not in seen:
                seen.add(p.product_id)
                out.append(_product_safety(p))
    return out


def build_advisory(causes: Iterable[CauseScore], ref: ReferenceData, vocab: SymptomVocabulary, *,
                   farmer_language: str | None = None, version: int = 1, max_causes: int = 3,
                   max_products: int = 8) -> AdvisoryResult:
    """Build the case card's possible causes and the proposed advisory, or refuse (escalate)."""
    max_products = max(1, max_products)
    ranked = list(causes)[:max_causes]
    if not ranked:
        return _refuse("No possible cause could be matched to the reference.")
    gs = ref.global_safety
    if gs.status != "VERIFIED" or not gs.general_safety_text.strip():
        return _refuse("The reference safety text is not verified yet, so no advice is drafted.")

    entries = {d.entry_id: d for d in ref.diseases}
    products_by_id = {p.product_id: p for p in ref.pesticides}
    used, notes = [], []
    for i, cs in enumerate(ranked):
        problem, practices, products, entry_notes = _check_entry(entries.get(cs.entry_id), products_by_id)
        if problem is not None:
            if i == 0:      # the best cause has no usable advice: never draft advice for a weaker one
                return AdvisoryResult(escalations=[problem], notes=entry_notes)
            notes.append(f"A lower-ranked possible cause ({cs.entry_id}) was left out because the "
                         "reference has no verified advice for it.")
            continue
        notes += entry_notes
        used.append((cs, entries[cs.entry_id], practices, products))

    for cap in dict.fromkeys(c for c in (max_products, 3, 1) if c <= max_products):
        text, safety = _compose(used, cap), _safety(ref, used, cap)
        if len(text) <= MAX_TEXT_CHARS and len(safety) <= MAX_SAFETY_ITEMS:
            break
    else:
        return _refuse("The reference advice is too long to draft automatically.")

    tag_desc = {t.id: t.description for t in vocab.data.context_tags}
    try:
        possible = []
        for cs, entry, _practices, _products in used:
            obs = [d for d in (vocab.describe(s) for s in cs.matched_symptoms) if d]
            obs += [f"Context: {tag_desc.get(t, t)}" for t in cs.context_matches]
            obs = obs[:10] or list(cs.matched_symptoms)[:10] or ["Matched in the reference"]
            possible.append(PossibleCause(
                cause=_cut(entry.common_name, 200) or entry.entry_id, supporting_observations=obs,
                citations=[_cite(ref, entry.entry_id, entry.source_ref.page_or_section,
                                 entry.symptom_description or entry.common_name)]))
        citations = [pc.citations[0] for pc in possible]
        citations.append(_cite(ref, "global_safety", gs.source_ref.page_or_section, gs.general_safety_text))
        if not vocab.verified:
            notes.insert(0, "The symptom vocabulary is a draft and has not been verified by a person.")
        if farmer_language and farmer_language.split("-")[0].lower() != "en":
            notes.append("This advice is in English only: the reference has no verified translation for "
                         "the farmer's language.")
        advisory = ProposedAdvisory(version=version, text=text, language="en", citations=citations,
                                    safety_instructions=safety,
                                    unverifiable_notes=list(dict.fromkeys(notes))[:10])
    except ValidationError:
        return _refuse("The reference data could not be turned into a valid case card.",
                       EscalationCode.INVALID_CITATION)
    return AdvisoryResult(possible_causes=possible, advisory=advisory, notes=notes)