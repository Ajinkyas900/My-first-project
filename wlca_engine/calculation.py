"""Deterministic WLCA calculation engine.

Modules are always kept separate (A1-A3, A4, A5, B1-B5, C1-C4, D) -- never
collapsed into a single attractive whole-life number before reporting
(spec Failure #9). Every ModuleResult carries the data_state and EPD id it
was computed with, so the QA and confidence engines can reason about it
without re-deriving anything.
"""
from __future__ import annotations

from .epd_repository import SelectionResult
from .models import DataState, LifecycleModule, MaterialInput, MaterialResult, ModuleResult
from .unit_conversion import MissingConversionData, NoConversionPath, convert_quantity

# Illustrative default transport factors (kgCO2e per tonne-km). A real
# deployment would source these from the applicable RICS/DEFRA dataset and
# version them like any other factor -- they are kept as plain constants
# here only to keep the demo self-contained, and are always disclosed as
# "default scenario" in the resulting ModuleResult notes.
TRANSPORT_FACTORS_KG_PER_TKM = {
    "road": 0.062,
    "rail": 0.028,
    "sea": 0.008,
}


def calculate_a1_a3(material: MaterialInput, selection: SelectionResult, current_data_state: DataState) -> ModuleResult:
    if selection.selected is None:
        return ModuleResult(
            LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[selection.rationale or "no approved EPD available -- A1-A3 not calculated for this item"],
        )

    epd = selection.selected
    qty = material.quantity
    if qty.value is None:
        return ModuleResult(
            LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, epd.dataset_id,
            notes=["quantity not supplied -- cannot calculate"],
        )

    density = material.get("density_kg_m3")
    thickness = material.get("thickness_mm")
    try:
        converted = convert_quantity(
            qty.value, qty.unit or "", epd.declared_unit.split("/")[-1],
            density_kg_m3=density.value if density.is_available else None,
            thickness_mm=thickness.value if thickness.is_available else None,
        )
    except (MissingConversionData, NoConversionPath) as exc:
        return ModuleResult(
            LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, epd.dataset_id,
            notes=[f"blocked: {exc}"],
        )

    co2e_kg = converted * epd.factor_value
    notes = [f"factor {epd.factor_value:g} {epd.declared_unit} from {epd.dataset_id} ({epd.source})"]
    if selection.needs_human_approval:
        notes.append("selected EPD pending human approval")
    return ModuleResult(LifecycleModule.A1_A3, co2e_kg, current_data_state, epd.dataset_id, notes)


def calculate_a4_transport(
    material: MaterialInput,
    mass_kg: float,
    distance_km_field_value: float | None,
    mode: str,
    distance_state: DataState,
) -> ModuleResult:
    if distance_km_field_value is None:
        return ModuleResult(
            LifecycleModule.A4, 0.0, DataState.MISSING_CRITICAL, None,
            notes=["transport distance not supplied -- A4 not calculated"],
        )
    factor = TRANSPORT_FACTORS_KG_PER_TKM.get(mode.lower())
    if factor is None:
        return ModuleResult(
            LifecycleModule.A4, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[f"unknown transport mode '{mode}' -- A4 not calculated"],
        )
    tonne_km = (mass_kg / 1000.0) * distance_km_field_value
    co2e_kg = tonne_km * factor
    notes = [f"{mode} transport, default scenario factor {factor} kgCO2e/tkm"]
    if distance_state != DataState.VERIFIED:
        notes.append(f"distance is {distance_state.value}, not client-verified")
    return ModuleResult(LifecycleModule.A4, co2e_kg, distance_state, None, notes)


def calculate_b_replacement(
    a1_a3_result: ModuleResult,
    reference_study_period_years: float,
    service_life_years: float | None,
    service_life_state: DataState,
) -> ModuleResult:
    """RSP / service life = replacement logic (spec section 18)."""
    if not service_life_years or service_life_years <= 0:
        return ModuleResult(
            LifecycleModule.B1_B5, 0.0, DataState.MISSING_CRITICAL, a1_a3_result.epd_dataset_id,
            notes=["service life not supplied -- replacement (B4/B5) not calculated"],
        )
    if service_life_years >= reference_study_period_years:
        return ModuleResult(
            LifecycleModule.B1_B5, 0.0, service_life_state, a1_a3_result.epd_dataset_id,
            notes=["service life >= reference study period -- no replacement required"],
        )
    import math

    num_replacements = math.ceil(reference_study_period_years / service_life_years) - 1
    co2e_kg = a1_a3_result.co2e_kg * num_replacements
    state = min([a1_a3_result.data_state, service_life_state], key=lambda s: s.confidence_weight)
    return ModuleResult(
        LifecycleModule.B1_B5, co2e_kg, state, a1_a3_result.epd_dataset_id,
        notes=[f"{num_replacements} replacement(s) over {reference_study_period_years:g}yr RSP "
               f"(service life {service_life_years:g}yr), re-embodying A1-A3 carbon per cycle"],
    )


def build_material_result(material: MaterialInput, module_results: list[ModuleResult]) -> MaterialResult:
    return MaterialResult(material.id, material.name, [r for r in module_results if r is not None])
