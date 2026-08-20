"""Dedicated MEP calculation engine (spec section 19).

MEP is deliberately NOT run through the same path as concrete. The reasons
from the spec: MEP items can be evidenced by a product EPD, by a CIBSE
TM65-style calculation, or only by equipment mass; they carry refrigerant
and operational load as well as embodied carbon; and they replace far more
often than structure. Treating an air-handling unit like a cubic metre of
concrete produces a confident-looking number with no basis.

Fallback hierarchy, highest evidence first:

    1. Product-specific EPD                      -> VERIFIED / ESTIMATED
    2. TM65-style calculation from equipment mass
       and material composition                  -> ESTIMATED
    3. Category mass-proxy factor                -> PROXY (+ data request)
    4. Nothing defensible                        -> MISSING_CRITICAL (blocked)

Tier 2 and 3 are explicitly labelled in the result notes so an assessor can
see which items are EPD-backed and which are not.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from . import scenarios as sc
from .epd_repository import EPDRepository, SelectionResult
from .models import DataState, LifecycleModule, MaterialInput, ModuleResult


class MEPEvidenceTier(str, Enum):
    PRODUCT_EPD = "product_epd"
    TM65 = "tm65_calculation"
    MASS_PROXY = "mass_proxy"
    NONE = "none"

    @property
    def data_state(self) -> DataState:
        return {
            MEPEvidenceTier.PRODUCT_EPD: DataState.VERIFIED,
            MEPEvidenceTier.TM65: DataState.ESTIMATED,
            MEPEvidenceTier.MASS_PROXY: DataState.PROXY,
            MEPEvidenceTier.NONE: DataState.MISSING_CRITICAL,
        }[self]


# TM65-style embodied carbon per kg of equipment, by dominant material
# composition. Illustrative: a real deployment uses the TM65 mid-level
# calculation with the manufacturer's declared bill of materials.
TM65_MATERIAL_FACTORS_KG_PER_KG: dict[str, float] = {
    "steel": 2.5,
    "aluminium": 9.2,
    "copper": 3.8,
    "plastic": 3.1,
    "electronics": 28.0,
    "mixed": 4.2,
}

# TM65 applies an uplift to account for manufacturing energy, packaging and
# unmodelled components that a pure bill-of-materials sum misses.
TM65_MANUFACTURING_UPLIFT = 1.30

# Last-resort proxy factors per kg of equipment, by MEP subsystem.
MEP_MASS_PROXY_KG_PER_KG: dict[str, float] = {
    "chiller": 5.8,
    "ahu": 4.4,
    "pump": 3.6,
    "fan": 4.0,
    "boiler": 3.2,
    "electrical_distribution": 5.1,
    "cabling": 6.4,
    "ductwork": 3.4,
    "pipework": 3.0,
    "default": 4.2,
}


@dataclass
class MEPEvidence:
    tier: MEPEvidenceTier
    factor_kg_per_kg: float | None
    dataset_id: str | None
    rationale: str
    needs_human_approval: bool = False


def classify_evidence(
    material: MaterialInput,
    epd_selection: SelectionResult | None,
) -> MEPEvidence:
    """Pick the highest tier of evidence actually available for this item."""
    # Tier 1: a product EPD that cleared the representativeness gate.
    if epd_selection is not None and epd_selection.selected is not None:
        epd = epd_selection.selected
        if not epd.is_generic:
            return MEPEvidence(
                MEPEvidenceTier.PRODUCT_EPD, epd.factor_value, epd.dataset_id,
                f"product EPD {epd.dataset_id} ({epd.source})",
                needs_human_approval=epd_selection.needs_human_approval,
            )

    # Tier 2: TM65-style calculation needs mass AND a declared composition.
    mass = material.get("equipment_mass_kg")
    composition = material.get("material_composition")
    if mass.is_available and composition.is_available:
        factor = TM65_MATERIAL_FACTORS_KG_PER_KG.get(str(composition.value).lower())
        if factor is not None:
            return MEPEvidence(
                MEPEvidenceTier.TM65, factor * TM65_MANUFACTURING_UPLIFT, None,
                f"TM65-style calculation: {composition.value} at {factor:g} kgCO2e/kg "
                f"with {TM65_MANUFACTURING_UPLIFT:.0%} manufacturing uplift",
            )

    # Tier 3: mass proxy needs mass and a recognised subsystem.
    if mass.is_available:
        subsystem = material.get("mep_subsystem")
        key = str(subsystem.value).lower() if subsystem.is_available else "default"
        factor = MEP_MASS_PROXY_KG_PER_KG.get(key, MEP_MASS_PROXY_KG_PER_KG["default"])
        return MEPEvidence(
            MEPEvidenceTier.MASS_PROXY, factor, None,
            f"category mass proxy for '{key}' at {factor:g} kgCO2e/kg -- "
            "lowest acceptable evidence tier; product EPD or TM65 data requested",
        )

    # Tier 4: nothing defensible. Equipment mass is the minimum viable input.
    return MEPEvidence(
        MEPEvidenceTier.NONE, None, None,
        "no product EPD, no TM65 composition data, and no equipment mass -- "
        "MEP embodied carbon cannot be calculated from any defensible basis",
    )


def calculate_mep_a1_a3(
    material: MaterialInput,
    epd_selection: SelectionResult | None,
) -> tuple[ModuleResult, MEPEvidence]:
    """A1-A3 for one MEP item, via the evidence hierarchy above."""
    evidence = classify_evidence(material, epd_selection)

    if evidence.tier is MEPEvidenceTier.NONE:
        return ModuleResult(
            LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[evidence.rationale],
        ), evidence

    if evidence.tier is MEPEvidenceTier.PRODUCT_EPD:
        epd = epd_selection.selected
        # A product EPD may be declared per unit rather than per kg.
        declared_basis = epd.declared_unit.split("/")[-1].lower()
        if declared_basis in ("item", "unit", "no"):
            count = material.quantity.value or 0
            co2e = count * epd.factor_value
            basis_note = f"{count:g} unit(s) x {epd.factor_value:g} {epd.declared_unit}"
        else:
            mass = material.get("equipment_mass_kg")
            if not mass.is_available:
                return ModuleResult(
                    LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, epd.dataset_id,
                    notes=[f"EPD {epd.dataset_id} is declared per {declared_basis} but no "
                           "equipment mass was supplied -- cannot convert without guessing"],
                ), evidence
            count = material.quantity.value or 1
            co2e = float(mass.value) * count * epd.factor_value
            basis_note = (f"{count:g} unit(s) x {float(mass.value):g} kg x "
                          f"{epd.factor_value:g} {epd.declared_unit}")
        notes = [f"{evidence.rationale}: {basis_note}"]
        if evidence.needs_human_approval:
            notes.append("selected EPD pending human approval")
        state = DataState.VERIFIED if material.get("manufacturer_epd").state == DataState.VERIFIED \
            else DataState.ESTIMATED
        return ModuleResult(LifecycleModule.A1_A3, co2e, state, epd.dataset_id, notes), evidence

    # Tiers 2 and 3 are both mass-driven.
    mass = float(material.get("equipment_mass_kg").value)
    count = material.quantity.value or 1
    co2e = mass * count * evidence.factor_kg_per_kg
    return ModuleResult(
        LifecycleModule.A1_A3, co2e, evidence.tier.data_state, None,
        notes=[f"{evidence.rationale}; {count:g} unit(s) x {mass:g} kg"],
    ), evidence


def mep_service_life(material: MaterialInput) -> tuple[float, DataState, str]:
    """MEP replaces far more often than structure, and the interval varies
    sharply by subsystem -- so it gets its own table rather than the generic
    category default."""
    f = material.get("service_life_years")
    if f.is_available:
        return float(f.value), f.state, "client-supplied service life"

    subsystem = material.get("mep_subsystem")
    key = str(subsystem.value).lower() if subsystem.is_available else "default"
    years = MEP_SERVICE_LIFE_YEARS.get(key, MEP_SERVICE_LIFE_YEARS["default"])
    return years, DataState.ESTIMATED, f"default scenario service life for '{key}': {years:g}yr"


MEP_SERVICE_LIFE_YEARS: dict[str, float] = {
    "chiller": 20.0,
    "ahu": 20.0,
    "pump": 15.0,
    "fan": 15.0,
    "boiler": 15.0,
    "electrical_distribution": 30.0,
    "cabling": 40.0,
    "ductwork": 30.0,
    "pipework": 30.0,
    "default": 20.0,
}


def mep_data_requests_needed(material: MaterialInput, evidence: MEPEvidence) -> list[str]:
    """Which fields would move this item up the evidence hierarchy. Feeds the
    request engine so MEP questions are about the *next tier of evidence*,
    not a generic 'please send more information'."""
    needed: list[str] = []
    if evidence.tier is MEPEvidenceTier.NONE:
        needed.append("equipment_mass_kg")
    if evidence.tier in (MEPEvidenceTier.MASS_PROXY, MEPEvidenceTier.NONE):
        needed.append("material_composition")
    if evidence.tier is not MEPEvidenceTier.PRODUCT_EPD:
        needed.append("manufacturer_epd")
    if not material.get("refrigerant_type").is_available:
        subsystem = str(material.get("mep_subsystem").value or "").lower()
        if subsystem in ("chiller", "ahu", "") or not material.get("mep_subsystem").is_available:
            needed.append("refrigerant_type")
    return needed
