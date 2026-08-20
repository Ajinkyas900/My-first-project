"""Defensibility scoring (spec section 11) and the "honesty layer" (section 46).

Deliberately not a single "accuracy %". The score answers a narrower and
more defensible question: **what fraction of the reported carbon is
evidence-backed?**

Scoring is done at *module* level, weighted by each module's share of the
total, rather than by taking each material's worst module. That distinction
matters once modules C1-C4 exist: those are almost always default-scenario
(PROXY) values, so a worst-module rule would peg every material at PROXY
forever and the score would stop responding to the thing that actually
drives accuracy -- whether A1-A3 and B6 are backed by real evidence.

Modules that are blocked at zero still carry weight, or a missing-critical
gap would silently vanish from a value-weighted average instead of dragging
the score down.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Assessment, DataState, DefensibilityLevel, LifecycleModule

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
    blocked_modules: list[str]

    @property
    def evidence_backed_pct(self) -> float:
        return self.verified_share_pct + self.estimated_share_pct


def compute_defensibility(assessment: Assessment) -> DefensibilityResult:
    modules = [
        (m, r)
        for m in assessment.material_results
        for r in m.module_results
        if r.module is not LifecycleModule.D  # D sits outside the reported total
    ]
    if not modules:
        return DefensibilityResult(0.0, DefensibilityLevel.SCREENING, 0, 0, 0, 0, [], [])

    total = sum(abs(r.co2e_kg) for _, r in modules)
    # A blocked module contributes 0 kg, so give every module a weight floor
    # -- otherwise a missing-critical gap disappears from the average.
    floor_weight = (total / len(modules) * 0.5) if total > 0 else 1.0

    weighted_sum = 0.0
    weight_total = 0.0
    state_weight: dict[DataState, float] = {s: 0.0 for s in DataState}
    weak_by_material: dict[str, float] = {}
    blocked: list[str] = []

    for material, result in modules:
        weight = max(abs(result.co2e_kg), floor_weight)
        weighted_sum += weight * result.data_state.confidence_weight
        weight_total += weight
        state_weight[result.data_state] += weight

        if result.data_state in (DataState.PROXY, DataState.MISSING_CRITICAL):
            weak_by_material[material.material_name] = (
                weak_by_material.get(material.material_name, 0.0) + weight
            )
        if result.data_state is DataState.MISSING_CRITICAL:
            blocked.append(f"{material.material_name} / {result.module.value}")

    score = (weighted_sum / weight_total) if weight_total else 0.0
    ranked_weak = sorted(weak_by_material.items(), key=lambda kv: kv[1], reverse=True)

    def share(state: DataState) -> float:
        return (state_weight[state] / weight_total * 100) if weight_total else 0.0

    return DefensibilityResult(
        score=score,
        level=classify_level(score),
        verified_share_pct=share(DataState.VERIFIED),
        estimated_share_pct=share(DataState.ESTIMATED),
        proxy_share_pct=share(DataState.PROXY),
        missing_share_pct=share(DataState.MISSING_CRITICAL),
        weakest_materials=[name for name, _ in ranked_weak[:5]],
        blocked_modules=blocked[:10],
    )


def honesty_layer(result: DefensibilityResult) -> str:
    """Spec section 46: state plainly what is known, what is estimated, what
    is unknown, and what would change the answer."""
    lines = [
        f"Defensibility: {result.level.value} "
        f"({result.score*100:.0f}% of reported carbon is evidence-backed).",
        f"What we know (verified source): {result.verified_share_pct:.0f}%. "
        f"What we estimate (disclosed assumption): {result.estimated_share_pct:.0f}%. "
        f"What rests on proxies: {result.proxy_share_pct:.0f}%. "
        f"What is missing and blocked: {result.missing_share_pct:.0f}%.",
    ]
    if result.blocked_modules:
        lines.append(
            "Not calculated (excluded from the total, not assumed to be zero): "
            + "; ".join(result.blocked_modules) + "."
        )
    if result.weakest_materials:
        lines.append(
            "What could change the answer: " + ", ".join(result.weakest_materials) +
            " carry the largest remaining uncertainty."
        )
        lines.append(
            "Highest-value next data request: "
            f"{result.weakest_materials[0]}."
        )
    else:
        lines.append("No material items remain in a proxy or missing-critical state.")
    return "\n".join(lines)
