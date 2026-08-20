"""Decarbonisation engine: turns hotspots into ranked, gated interventions
(spec sections 27-30). A carbon saving alone is never sufficient -- every
intervention must also pass practicality gates (spec Failure #14) before it
can be surfaced as a recommendation, and ranking is driven by an explicit
Impact Score rather than carbon saving alone."""
from __future__ import annotations

from dataclasses import dataclass, field

from .hotspot import Hotspot
from .models import RecommendationDecision

# Practicality gates an intervention must clear before it can ever be
# recommended, regardless of how attractive its carbon saving looks.
GATES = ("structural", "fire", "durability", "availability", "programme", "regulatory", "client_requirements")


@dataclass
class Intervention:
    id: str
    target_category: str
    name: str
    description: str
    carbon_saving_pct_of_material: float  # fraction of that material's own A1-A3 total
    cost_delta_pct: float                  # + more expensive, - cheaper, relative to baseline
    feasibility: float                     # 0-1
    gates_passed: dict[str, bool] = field(default_factory=lambda: {g: True for g in GATES})

    @property
    def passes_all_gates(self) -> bool:
        return all(self.gates_passed.values())

    @property
    def failed_gates(self) -> list[str]:
        return [g for g, ok in self.gates_passed.items() if not ok]


# Small seed library. A real deployment would maintain this per-region,
# per-category, and keep it under the same versioning discipline as EPDs.
INTERVENTION_LIBRARY: list[Intervention] = [
    Intervention("low-carbon-mix", "concrete", "Low-carbon concrete mix (GGBS/PFA substitution)",
                 "Partial cement replacement with GGBS or PFA to reduce A1-A3 without changing the structural system.",
                 carbon_saving_pct_of_material=0.18, cost_delta_pct=0.02, feasibility=0.9),
    Intervention("reduce-cement", "concrete", "Reduce cement content via mix optimisation",
                 "Optimise mix design and reduce over-specification while meeting strength/durability requirements.",
                 carbon_saving_pct_of_material=0.12, cost_delta_pct=-0.03, feasibility=0.75),
    Intervention("alt-structure", "concrete", "Alternative structural system",
                 "Move to a lighter structural system (e.g. post-tensioned slab, hybrid timber-concrete).",
                 carbon_saving_pct_of_material=0.30, cost_delta_pct=0.10, feasibility=0.35),
    Intervention("recycled-steel", "steel", "Increase recycled content",
                 "Specify higher recycled-content steel from an EAF-route supplier.",
                 carbon_saving_pct_of_material=0.22, cost_delta_pct=-0.01, feasibility=0.8),
    Intervention("mep-optimisation", "mep", "MEP system right-sizing and low-GWP refrigerant",
                 "Right-size plant against the actual energy model and specify a low-GWP refrigerant.",
                 carbon_saving_pct_of_material=0.20, cost_delta_pct=-0.02, feasibility=0.7),
    Intervention("facade-optimisation", "facade", "Facade system optimisation",
                 "Reduce frame mass and optimise glazing ratio while meeting daylight/thermal targets.",
                 carbon_saving_pct_of_material=0.15, cost_delta_pct=0.04, feasibility=0.6),
    Intervention("material-reuse", "default", "Material reuse / salvage",
                 "Reuse salvaged structural or facade elements where condition and programme allow.",
                 carbon_saving_pct_of_material=0.10, cost_delta_pct=-0.05, feasibility=0.4),
]


@dataclass
class Recommendation:
    intervention: Intervention
    hotspot: Hotspot
    carbon_saving_tco2e: float
    cost_delta_pct: float
    impact_score: float
    decision: RecommendationDecision
    excluded_reason: str | None = None


def _cost_attractiveness(cost_delta_pct: float) -> float:
    # Cheaper-and-lower-carbon scores highest; expensive options are
    # penalised but never zeroed out (a very high-carbon-saving, high-cost
    # option can still rank if feasibility/confidence are strong).
    return max(0.1, 1.0 - max(0.0, cost_delta_pct) * 2.0 + max(0.0, -cost_delta_pct))


def score_recommendation(intervention: Intervention, hotspot: Hotspot, data_confidence: float) -> Recommendation:
    carbon_saving_tco2e = hotspot.co2e_tonnes * intervention.carbon_saving_pct_of_material

    if not intervention.passes_all_gates:
        return Recommendation(
            intervention, hotspot, carbon_saving_tco2e, intervention.cost_delta_pct,
            impact_score=0.0, decision=RecommendationDecision.MONITOR,
            excluded_reason=f"fails gate(s): {', '.join(intervention.failed_gates)} -- not recommended",
        )

    normalised_saving = min(1.0, hotspot.pct_of_total / 100.0 * intervention.carbon_saving_pct_of_material * 4)
    impact_score = (
        normalised_saving
        * intervention.feasibility
        * _cost_attractiveness(intervention.cost_delta_pct)
        * data_confidence
    )

    if impact_score >= 0.35 and intervention.feasibility >= 0.6:
        decision = RecommendationDecision.DO
    elif impact_score >= 0.35:
        decision = RecommendationDecision.INVESTIGATE
    elif carbon_saving_tco2e > 0 and intervention.feasibility < 0.6:
        decision = RecommendationDecision.TEST
    else:
        decision = RecommendationDecision.MONITOR

    return Recommendation(intervention, hotspot, carbon_saving_tco2e, intervention.cost_delta_pct, impact_score, decision)


def recommend_for_hotspots(
    hotspots: list[Hotspot],
    category_by_material_id: dict[str, str],
    data_confidence_by_material_id: dict[str, float],
    library: list[Intervention] | None = None,
) -> list[Recommendation]:
    library = library or INTERVENTION_LIBRARY
    recs: list[Recommendation] = []
    for h in hotspots:
        if not h.avoidable:
            continue
        category = category_by_material_id.get(h.material_id, "")
        confidence = data_confidence_by_material_id.get(h.material_id, 0.5)
        candidates = [i for i in library if i.target_category == category]
        for intervention in candidates:
            recs.append(score_recommendation(intervention, h, confidence))
    recs.sort(key=lambda r: r.impact_score, reverse=True)
    return recs


def cost_carbon_narrative(a: Recommendation, b: Recommendation) -> str:
    """Compares two recommendations the way spec section 29 asks for."""
    if b.carbon_saving_tco2e == 0 or b.cost_delta_pct == 0:
        return f"{a.intervention.name} saves {a.carbon_saving_tco2e:.0f} tCO2e."
    saving_ratio = a.carbon_saving_tco2e / b.carbon_saving_tco2e * 100
    cost_ratio = (abs(a.cost_delta_pct) / abs(b.cost_delta_pct) * 100) if b.cost_delta_pct else float("inf")
    return (
        f"{a.intervention.name} provides {saving_ratio:.0f}% of the carbon reduction of "
        f"{b.intervention.name} at {cost_ratio:.0f}% of the incremental cost."
    )
