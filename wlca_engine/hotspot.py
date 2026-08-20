"""Hotspot analysis: ranks materials/modules by contribution and flags which
are plausibly avoidable, feeding the decarbonisation engine (spec section 27:
don't just observe the hotspot, say which are avoidable and worth acting on)."""
from __future__ import annotations

from dataclasses import dataclass

from .models import Assessment, LifecycleModule, MaterialResult

# Categories where a credible, generally-available lower-carbon alternative
# exists (design substitution, mix optimisation, alternative structural
# system, ...). This is the kind of table a real deployment would maintain
# alongside the intervention library.
AVOIDABLE_CATEGORIES = {"concrete", "steel", "insulation", "glazing", "facade", "mep"}


@dataclass
class Hotspot:
    material_id: str
    material_name: str
    co2e_tonnes: float
    pct_of_total: float
    module_breakdown: dict[str, float]
    avoidable: bool


def analyse_hotspots(assessment: Assessment, category_by_material_id: dict[str, str]) -> list[Hotspot]:
    total = assessment.total_co2e_kg or 1.0
    hotspots: list[Hotspot] = []
    for m in assessment.material_results:
        breakdown: dict[str, float] = {}
        for r in m.module_results:
            breakdown[r.module.value] = breakdown.get(r.module.value, 0.0) + r.co2e_kg / 1000.0
        category = category_by_material_id.get(m.material_id, "")
        hotspots.append(Hotspot(
            material_id=m.material_id,
            material_name=m.material_name,
            co2e_tonnes=m.total_co2e_kg / 1000.0,
            pct_of_total=m.total_co2e_kg / total * 100,
            module_breakdown=breakdown,
            avoidable=category in AVOIDABLE_CATEGORIES,
        ))
    hotspots.sort(key=lambda h: h.co2e_tonnes, reverse=True)
    return hotspots


def largest_avoidable_hotspot(hotspots: list[Hotspot]) -> Hotspot | None:
    for h in hotspots:
        if h.avoidable:
            return h
    return None
