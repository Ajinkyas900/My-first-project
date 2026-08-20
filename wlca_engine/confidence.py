"""Defensibility scoring (spec section 11) and the "honesty layer" (section 46).

Deliberately not a single "accuracy %". The score measures how reproducible
and evidence-backed the assessment is, weighted towards materials that make
up a larger share of the total (so a missing-critical gap on a big-ticket
item hurts the score far more than one on a trivial line item) -- including
items currently blocked at zero pending client data, which would otherwise
disappear from a naive value-weighted average.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Assessment, DataState, DefensibilityLevel, MaterialResult

_LEVEL_BANDS = [
    (0.97, DefensibilityLevel.VERIFIED_ASSESSMENT),
    (0.90, DefensibilityLevel.SPECIFICATION),
    (0.75, DefensibilityLevel.DESIGN),
    (0.0, DefensibilityLevel.SCREENING),
]


def classify_level(score: float) -> DefensibilityLevel:
    for threshold, level in _LEVEL_BANDS:
        if score >= threshold:
            return level
    return DefensibilityLevel.SCREENING


@dataclass
class DefensibilityResult:
    score: float
    level: DefensibilityLevel
    verified_share_pct: float
    estimated_share_pct: float
    proxy_share_pct: float
    missing_share_pct: float
    weakest_materials: list[str]


def compute_defensibility(assessment: Assessment) -> DefensibilityResult:
    materials: list[MaterialResult] = assessment.material_results
    n = len(materials) or 1
    total = assessment.total_co2e_kg
    # Materials blocked at zero still need a non-zero weight, or a
    # missing-critical item would silently vanish from the average instead
    # of dragging the score down. Floor each weight at half the "typical"
    # material share.
    floor_weight = (total / n * 0.5) if total > 0 else 1.0

    weighted_sum = 0.0
    weight_total = 0.0
    state_weight: dict[DataState, float] = {s: 0.0 for s in DataState}
    weakest: list[tuple[float, str]] = []

    for m in materials:
        weight = max(m.total_co2e_kg, floor_weight)
        state = m.worst_data_state
        weighted_sum += weight * state.confidence_weight
        weight_total += weight
        state_weight[state] += weight
        if state in (DataState.PROXY, DataState.MISSING_CRITICAL):
            weakest.append((weight, m.material_name))

    score = (weighted_sum / weight_total) if weight_total else 0.0
    weakest.sort(key=lambda pair: pair[0], reverse=True)

    def share(state: DataState) -> float:
        return (state_weight[state] / weight_total * 100) if weight_total else 0.0

    return DefensibilityResult(
        score=score,
        level=classify_level(score),
        verified_share_pct=share(DataState.VERIFIED),
        estimated_share_pct=share(DataState.ESTIMATED),
        proxy_share_pct=share(DataState.PROXY),
        missing_share_pct=share(DataState.MISSING_CRITICAL),
        weakest_materials=[name for _, name in weakest[:5]],
    )


def honesty_layer(result: DefensibilityResult) -> str:
    lines = [
        f"Defensibility: {result.level.value} ({result.score*100:.0f}% reproducibility/evidence score).",
        f"Known (verified): {result.verified_share_pct:.0f}%. "
        f"Estimated: {result.estimated_share_pct:.0f}%. "
        f"Proxy substitutes: {result.proxy_share_pct:.0f}%. "
        f"Missing-critical: {result.missing_share_pct:.0f}%.",
    ]
    if result.weakest_materials:
        lines.append(
            "What could change the answer: " + ", ".join(result.weakest_materials) +
            " carry the largest remaining uncertainty."
        )
        lines.append(
            "Recommended next step: request client/manufacturer data for "
            f"{result.weakest_materials[0]} first -- it is the highest-value open question."
        )
    else:
        lines.append("No material items remain in a proxy or missing-critical state.")
    return "\n".join(lines)
