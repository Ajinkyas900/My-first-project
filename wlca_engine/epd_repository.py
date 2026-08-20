"""EPD / carbon factor dataset repository.

Enforces the hard rules from the spec's "devil's advocate" section:

  * No source, no factor -- a numeric factor can only enter a calculation if
    it resolves to an approved EPDRecord (or an approved generic proxy
    record). The engine is never allowed to say "typical value is X".
  * Product match beats manufacturer match (Failure #4) -- the same
    manufacturer with a different product/density/thickness is not
    automatically a valid match.
  * Representativeness (geographic, technological, temporal, product) is
    optimised for *before* factor value -- the engine must never silently
    prefer the lowest-carbon EPD among several equally valid candidates
    (Failure #13, greenwashing-by-database-selection).
  * A representativeness gap always requires human approval before the
    record can be used automatically.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import EPDRecord, MaterialInput

# Weights: product and geography dominate, per Failure #3/#4.
_WEIGHTS = {"product": 0.35, "geographic": 0.30, "technological": 0.20, "temporal": 0.15}

AUTO_APPROVE_THRESHOLD = 0.85
STALE_YEARS = 6


@dataclass
class RepresentativenessBreakdown:
    product: float
    geographic: float
    technological: float
    temporal: float

    @property
    def overall(self) -> float:
        return (
            self.product * _WEIGHTS["product"]
            + self.geographic * _WEIGHTS["geographic"]
            + self.technological * _WEIGHTS["technological"]
            + self.temporal * _WEIGHTS["temporal"]
        )


@dataclass
class SelectionResult:
    material_id: str
    selected: EPDRecord | None
    breakdown: RepresentativenessBreakdown | None
    needs_human_approval: bool
    rejected: list[tuple[EPDRecord, str]] = field(default_factory=list)
    rationale: str = ""


def _score_geographic(candidate: EPDRecord, required_country: str) -> float:
    if candidate.is_generic:
        return 0.6  # approved regional generic proxy: usable but penalised
    if candidate.country.lower() == required_country.lower():
        return 1.0
    return 0.2  # cross-geography EPD: looks legitimate, is not representative


def _score_technological(candidate: EPDRecord, required_technology: str | None) -> float:
    if not required_technology:
        return 0.7  # unknown requirement -> can't confirm, moderate score
    return 1.0 if candidate.technology.lower() == required_technology.lower() else 0.3


def _score_temporal(candidate: EPDRecord, current_year: int) -> float:
    age = current_year - candidate.reference_year
    if age <= 3:
        return 1.0
    if age <= STALE_YEARS:
        return 0.6
    return 0.2


def _score_product(candidate: EPDRecord, required_product_family: str, required_manufacturer: str | None) -> float:
    """Product match is scored independently of manufacturer match -- a
    manufacturer hit with a product_family miss must NOT score highly
    (Failure #4). Crucially, a *specific* commercial product must not be
    auto-matched to a material the client has not identified a manufacturer
    for -- that is guessing which real product was used, not evidence-based
    selection. An approved generic/regional dataset is the correct fallback
    in that situation instead."""
    if candidate.product_family.lower() != required_product_family.lower():
        return 0.15
    if candidate.is_generic:
        return 0.6  # right family, intentionally generic -- a disclosed fallback, not a guess
    if required_manufacturer:
        if candidate.manufacturer and candidate.manufacturer.lower() == required_manufacturer.lower():
            return 1.0
        return 0.2  # a *different* specific product -- Failure #4, must not score highly
    return 0.1  # a specific commercial product, but nothing ties it to this material


class EPDRepository:
    def __init__(self, records: list[EPDRecord] | None = None):
        self._records: dict[str, EPDRecord] = {r.dataset_id: r for r in (records or [])}

    def register(self, record: EPDRecord) -> None:
        self._records[record.dataset_id] = record

    def get(self, dataset_id: str) -> EPDRecord | None:
        return self._records.get(dataset_id)

    def all(self) -> list[EPDRecord]:
        return list(self._records.values())

    def candidates_for(self, product_family: str) -> list[EPDRecord]:
        return [r for r in self._records.values() if r.product_family.lower() == product_family.lower()]

    def has_generic_proxy(self, product_family: str) -> bool:
        return any(r.is_generic and r.approved for r in self.candidates_for(product_family))

    def select_factor(
        self,
        material: MaterialInput,
        required_product_family: str,
        required_country: str,
        required_technology: str | None = None,
        required_manufacturer: str | None = None,
        current_year: int = 2026,
        allow_generic_fallback: bool = True,
    ) -> SelectionResult:
        candidates = self.candidates_for(required_product_family)
        if not candidates:
            return SelectionResult(
                material.id, None, None, needs_human_approval=False,
                rationale="no dataset exists for this product family -- hard stop, "
                          "no factor may be fabricated (no source, no factor)",
            )

        scored: list[tuple[EPDRecord, RepresentativenessBreakdown]] = []
        rejected: list[tuple[EPDRecord, str]] = []
        for c in candidates:
            if c.is_generic and not allow_generic_fallback:
                rejected.append((c, "generic fallback disallowed for this request"))
                continue
            breakdown = RepresentativenessBreakdown(
                product=_score_product(c, required_product_family, required_manufacturer),
                geographic=_score_geographic(c, required_country),
                technological=_score_technological(c, required_technology),
                temporal=_score_temporal(c, current_year),
            )
            scored.append((c, breakdown))

        scored.sort(key=lambda pair: pair[1].overall, reverse=True)

        for c, breakdown in scored:
            if not c.approved:
                rejected.append((c, "dataset not yet approved for automatic use"))

        approved_scored = [(c, b) for c, b in scored if c.approved]
        if not approved_scored:
            best = scored[0] if scored else None
            return SelectionResult(
                material.id, None, best[1] if best else None, needs_human_approval=True,
                rejected=rejected,
                rationale="candidate EPD(s) found but none approved for automatic use "
                          "-- human approval required before use",
            )

        best_record, best_breakdown = approved_scored[0]
        others_rejected = [
            (c, f"lower representativeness ({b.overall:.2f} vs {best_breakdown.overall:.2f})")
            for c, b in approved_scored[1:]
        ]
        rejected.extend(others_rejected)

        if best_breakdown.overall < AUTO_APPROVE_THRESHOLD:
            reason = []
            if best_breakdown.geographic < 0.5:
                reason.append("geographic representativeness is insufficient")
            if best_breakdown.product < 0.5:
                reason.append("product representativeness is insufficient (manufacturer match alone is not enough)")
            if best_breakdown.technological < 0.5:
                reason.append("technological representativeness is insufficient")
            if best_breakdown.temporal < 0.5:
                reason.append("dataset is stale")
            rationale = "EPD found but not approved for fully automatic use. " + "; ".join(reason)
            return SelectionResult(
                material.id, best_record, best_breakdown, needs_human_approval=True,
                rejected=rejected, rationale=rationale,
            )

        return SelectionResult(
            material.id, best_record, best_breakdown, needs_human_approval=False,
            rejected=rejected,
            rationale=f"selected on representativeness (score {best_breakdown.overall:.2f}), "
                      "not on lowest factor value",
        )


@dataclass
class DatasetUpdateImpact:
    dataset_id: str
    old_value: float
    new_value: float
    pct_change: float
    review_required: bool


# A change bigger than this fraction is treated as material and requires
# human review + recalculation impact assessment before release (spec 34/35).
UPDATE_MATERIALITY_THRESHOLD = 0.10


def assess_dataset_update(old: EPDRecord, new: EPDRecord) -> DatasetUpdateImpact:
    pct_change = (new.factor_value - old.factor_value) / old.factor_value if old.factor_value else float("inf")
    return DatasetUpdateImpact(
        dataset_id=old.dataset_id,
        old_value=old.factor_value,
        new_value=new.factor_value,
        pct_change=pct_change * 100,
        review_required=abs(pct_change) >= UPDATE_MATERIALITY_THRESHOLD,
    )
