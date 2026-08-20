"""Deterministic WLCA calculation engine, modules A1-A3 through D.

Modules are always kept separate and never collapsed into a single
attractive whole-life number (spec Failure #9 / section 21). Module D in
particular is calculated but never netted off against A-C.

Every ModuleResult carries the data_state and EPD id it was computed with,
plus notes naming any default scenario used, so the QA, confidence and
reporting layers can reason about provenance without re-deriving anything.

Nothing in this module invents a factor: A1-A3 comes from an approved EPD
record, and every secondary number comes from `scenarios.py` and is
labelled as a disclosed default when used.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import scenarios as sc
from .epd_repository import SelectionResult
from .models import (
    DataState,
    EndOfLifeRoute,
    LifecycleModule,
    MaterialInput,
    MaterialResult,
    ModuleResult,
)
from .unit_conversion import MissingConversionData, NoConversionPath, convert_quantity


@dataclass
class MaterialContext:
    """Everything the module calculators need about one material, resolved
    once so each module doesn't re-derive it (and can't disagree about it)."""

    material: MaterialInput
    mass_kg: float | None
    mass_state: DataState
    mass_note: str | None
    a1a3: ModuleResult
    service_life_years: float
    service_life_state: DataState
    end_of_life_route: EndOfLifeRoute
    eol_route_state: DataState
    rsp_years: float

    @property
    def category(self) -> str:
        return self.material.category

    @property
    def replacements(self) -> int:
        """Number of *additional* installations over the study period."""
        if self.service_life_years <= 0 or self.service_life_years >= self.rsp_years:
            return 0
        return math.ceil(self.rsp_years / self.service_life_years) - 1

    @property
    def total_installations(self) -> int:
        return 1 + self.replacements

    def blocked(self) -> bool:
        return self.a1a3.data_state == DataState.MISSING_CRITICAL


def _worst(*states: DataState) -> DataState:
    return min(states, key=lambda s: s.confidence_weight)


def _field(material: MaterialInput, name: str):
    return material.get(name)


# ---------------------------------------------------------------- A1-A3

def calculate_a1_a3(
    material: MaterialInput,
    selection: SelectionResult,
    current_data_state: DataState,
) -> ModuleResult:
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

    density = _field(material, "density_kg_m3")
    thickness = _field(material, "thickness_mm")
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


# ------------------------------------------------------------------- A4

def calculate_a4(ctx: MaterialContext) -> ModuleResult | None:
    if ctx.blocked() or ctx.mass_kg is None:
        return None

    distance_field = _field(ctx.material, "transport_distance_km")
    mode_field = _field(ctx.material, "transport_mode")

    notes: list[str] = []
    if distance_field.is_available:
        distance, distance_state = distance_field.value, distance_field.state
    else:
        distance, distance_state = sc.DEFAULT_A4_DISTANCE_KM, DataState.PROXY
        notes.append(f"default scenario distance {distance:g} km (client data not supplied)")

    mode = mode_field.value if mode_field.is_available else sc.DEFAULT_TRANSPORT_MODE
    factor = sc.TRANSPORT_FACTORS_KG_PER_TKM.get(str(mode).lower())
    if factor is None:
        return ModuleResult(
            LifecycleModule.A4, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[f"unrecognised transport mode '{mode}' -- A4 not calculated rather than assumed"],
        )
    if not mode_field.is_available:
        notes.append(f"default scenario mode '{mode}'")

    # Transport carries the delivered mass, i.e. installed plus wastage.
    wastage = _resolve_wastage(ctx)[0]
    delivered_mass = ctx.mass_kg * ctx.total_installations * (1 + wastage)
    co2e = (delivered_mass / 1000.0) * distance * factor
    notes.insert(0, f"{mode} transport at {factor} kgCO2e/tkm over {distance:g} km, "
                    f"{ctx.total_installations} installation(s) incl. {wastage:.0%} wastage")
    return ModuleResult(
        LifecycleModule.A4, co2e, _worst(ctx.mass_state, distance_state), None, notes,
    )


# ------------------------------------------------------------------- A5

def _resolve_wastage(ctx: MaterialContext) -> tuple[float, DataState, str]:
    f = _field(ctx.material, "wastage_rate")
    if f.is_available:
        return float(f.value), f.state, "client-supplied wastage rate"
    rate = sc.lookup(sc.DEFAULT_WASTAGE_RATE, ctx.category)
    return rate, DataState.ESTIMATED, f"default scenario wastage {rate:.0%}"


def calculate_a5(ctx: MaterialContext, gia_m2: float | None, gia_state: DataState) -> ModuleResult | None:
    """A5 = carbon embodied in material wasted during construction, plus a
    share of site activity. Site activity is apportioned by mass share and
    added once at project level by `calculate_a5_site`."""
    if ctx.blocked() or ctx.mass_kg is None:
        return None

    wastage, wastage_state, wastage_note = _resolve_wastage(ctx)
    # Wasted material carries its product carbon and its disposal.
    a1a3_per_install = ctx.a1a3.co2e_kg
    wasted_product = a1a3_per_install * ctx.total_installations * wastage
    eol_factors = sc.END_OF_LIFE_FACTORS[ctx.end_of_life_route]
    wasted_mass = ctx.mass_kg * ctx.total_installations * wastage
    wasted_disposal = wasted_mass * (eol_factors["c3"] + eol_factors["c4"])

    co2e = wasted_product + wasted_disposal
    return ModuleResult(
        LifecycleModule.A5, co2e,
        _worst(ctx.a1a3.data_state, wastage_state),
        ctx.a1a3.epd_dataset_id,
        notes=[f"{wastage_note}; wasted material product carbon + disposal "
               f"({ctx.end_of_life_route.value} route)"],
    )


def calculate_a5_site(gia_m2: float | None, gia_state: DataState) -> ModuleResult | None:
    """Site activity (plant, temporary works, site energy), a project-level
    quantity rather than a per-material one."""
    if gia_m2 is None:
        return None
    rate = sc.DEFAULT_SITE_ACTIVITY_KG_PER_M2_GIA
    return ModuleResult(
        LifecycleModule.A5, gia_m2 * rate, DataState.PROXY, None,
        notes=[f"site activity default scenario {rate:g} kgCO2e/m2 GIA "
               "(no project construction-energy data supplied)"],
    )


# ------------------------------------------------------------------- B1

def calculate_b1_refrigerant(ctx: MaterialContext) -> ModuleResult | None:
    """In-use refrigerant leakage. Only applies where a refrigerant is
    declared -- never assumed for an arbitrary material."""
    refrigerant = _field(ctx.material, "refrigerant_type")
    charge = _field(ctx.material, "refrigerant_charge_kg")
    if not refrigerant.is_available and not charge.is_available:
        return None

    if not (refrigerant.is_available and charge.is_available):
        missing = "type" if not refrigerant.is_available else "charge (kg)"
        return ModuleResult(
            LifecycleModule.B1, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[f"refrigerant {missing} not supplied -- B1 not calculated rather than assumed"],
        )

    gwp = sc.REFRIGERANT_GWP.get(str(refrigerant.value).upper())
    if gwp is None:
        return ModuleResult(
            LifecycleModule.B1, 0.0, DataState.MISSING_CRITICAL, None,
            notes=[f"no GWP value held for refrigerant '{refrigerant.value}' -- "
                   "B1 not calculated (no source, no factor)"],
        )

    leak_field = _field(ctx.material, "refrigerant_leakage_pct_per_year")
    if leak_field.is_available:
        leak_rate, leak_state = float(leak_field.value), leak_field.state
        leak_note = "client-supplied leakage rate"
    else:
        leak_rate, leak_state = sc.DEFAULT_REFRIGERANT_LEAKAGE_PCT_PER_YEAR, DataState.ESTIMATED
        leak_note = f"default scenario leakage {leak_rate:.1%}/yr"

    charge_kg = float(charge.value)
    operational = charge_kg * leak_rate * ctx.rsp_years * gwp
    end_of_life = charge_kg * sc.DEFAULT_REFRIGERANT_END_OF_LIFE_LOSS_PCT * gwp * ctx.total_installations
    return ModuleResult(
        LifecycleModule.B1, operational + end_of_life,
        _worst(refrigerant.state, charge.state, leak_state), None,
        notes=[f"{refrigerant.value} GWP {gwp:g}, charge {charge_kg:g} kg, {leak_note} "
               f"over {ctx.rsp_years:g}yr, plus {sc.DEFAULT_REFRIGERANT_END_OF_LIFE_LOSS_PCT:.0%} "
               "end-of-life loss per installation"],
    )


# --------------------------------------------------------------- B2 / B3

def calculate_b2_maintenance(ctx: MaterialContext) -> ModuleResult | None:
    if ctx.blocked():
        return None
    rate = sc.lookup(sc.DEFAULT_MAINTENANCE_RATE_PER_YEAR, ctx.category)
    if not rate:
        return None
    co2e = ctx.a1a3.co2e_kg * rate * ctx.rsp_years
    return ModuleResult(
        LifecycleModule.B2, co2e, DataState.PROXY, ctx.a1a3.epd_dataset_id,
        notes=[f"default scenario maintenance {rate:.1%} of A1-A3 per year over {ctx.rsp_years:g}yr"],
    )


def calculate_b3_repair(ctx: MaterialContext) -> ModuleResult | None:
    if ctx.blocked():
        return None
    fraction = sc.lookup(sc.DEFAULT_REPAIR_FRACTION_OF_A1A3, ctx.category)
    if not fraction:
        return None
    return ModuleResult(
        LifecycleModule.B3, ctx.a1a3.co2e_kg * fraction, DataState.PROXY, ctx.a1a3.epd_dataset_id,
        notes=[f"default scenario repair {fraction:.0%} of A1-A3 across the study period"],
    )


# ------------------------------------------------------------------- B4

def calculate_b4_replacement(ctx: MaterialContext) -> ModuleResult | None:
    """RSP / service life = replacement logic (spec section 18).

    Each replacement re-embodies the product carbon (A1-A3) and its
    transport (A4); the removed item's disposal is handled in C.
    """
    if ctx.blocked():
        return None
    if ctx.replacements == 0:
        return ModuleResult(
            LifecycleModule.B4, 0.0, ctx.service_life_state, ctx.a1a3.epd_dataset_id,
            notes=[f"service life {ctx.service_life_years:g}yr >= RSP {ctx.rsp_years:g}yr "
                   "-- no replacement required"],
        )
    co2e = ctx.a1a3.co2e_kg * ctx.replacements
    return ModuleResult(
        LifecycleModule.B4, co2e,
        _worst(ctx.a1a3.data_state, ctx.service_life_state), ctx.a1a3.epd_dataset_id,
        notes=[f"{ctx.replacements} replacement(s) over {ctx.rsp_years:g}yr RSP "
               f"(service life {ctx.service_life_years:g}yr), re-embodying A1-A3 per cycle"],
    )


# --------------------------------------------------------------- B6 / B7

def calculate_b6_operational_energy(
    annual_kwh: float | None,
    annual_kwh_state: DataState,
    grid_factor: float | None,
    grid_factor_state: DataState,
    rsp_years: float,
    decarbonisation_pct_per_year: float | None,
) -> ModuleResult:
    """B6 is project-level. Without an energy model the engine reports it as
    not calculated and raises a data request -- it never invents consumption."""
    if annual_kwh is None:
        return ModuleResult(
            LifecycleModule.B6, 0.0, DataState.MISSING_CRITICAL, None,
            notes=["no energy model or metered consumption supplied -- B6 not calculated"],
        )
    if grid_factor is None:
        return ModuleResult(
            LifecycleModule.B6, 0.0, DataState.MISSING_CRITICAL, None,
            notes=["no grid carbon factor supplied for the project location -- "
                   "B6 not calculated (no source, no factor)"],
        )

    notes = [f"{annual_kwh:g} kWh/yr at {grid_factor:g} kgCO2e/kWh over {rsp_years:g}yr"]
    if decarbonisation_pct_per_year:
        # Geometric decay of the grid factor year on year.
        rate = 1.0 - decarbonisation_pct_per_year
        total = sum(annual_kwh * grid_factor * (rate ** year) for year in range(int(rsp_years)))
        notes.append(f"grid decarbonisation applied at {decarbonisation_pct_per_year:.1%}/yr")
    else:
        total = annual_kwh * grid_factor * rsp_years
        notes.append("no grid decarbonisation trajectory supplied -- factor held flat "
                     "(conservative; likely overstates later years)")
    return ModuleResult(
        LifecycleModule.B6, total, _worst(annual_kwh_state, grid_factor_state), None, notes,
    )


def calculate_b7_water(annual_m3: float | None, state: DataState, rsp_years: float) -> ModuleResult | None:
    if annual_m3 is None:
        return None
    factor = sc.DEFAULT_WATER_FACTOR_KG_PER_M3
    return ModuleResult(
        LifecycleModule.B7, annual_m3 * factor * rsp_years, _worst(state, DataState.ESTIMATED), None,
        notes=[f"{annual_m3:g} m3/yr at default scenario {factor:g} kgCO2e/m3 over {rsp_years:g}yr"],
    )


# ------------------------------------------------------------- C1 - C4, D

def calculate_c1_deconstruction(ctx: MaterialContext) -> ModuleResult | None:
    if ctx.blocked() or ctx.mass_kg is None:
        return None
    mass = ctx.mass_kg * ctx.total_installations
    return ModuleResult(
        LifecycleModule.C1, mass * sc.DEFAULT_C1_KG_PER_KG, DataState.PROXY, None,
        notes=[f"default scenario deconstruction {sc.DEFAULT_C1_KG_PER_KG:g} kgCO2e/kg "
               f"over {ctx.total_installations} installation(s)"],
    )


def calculate_c2_transport(ctx: MaterialContext) -> ModuleResult | None:
    if ctx.blocked() or ctx.mass_kg is None:
        return None
    distance_field = _field(ctx.material, "eol_transport_distance_km")
    if distance_field.is_available:
        distance, state, note = float(distance_field.value), distance_field.state, "client-supplied"
    else:
        distance, state, note = sc.DEFAULT_C2_DISTANCE_KM, DataState.PROXY, "default scenario"
    factor = sc.TRANSPORT_FACTORS_KG_PER_TKM[sc.DEFAULT_TRANSPORT_MODE]
    mass = ctx.mass_kg * ctx.total_installations
    return ModuleResult(
        LifecycleModule.C2, (mass / 1000.0) * distance * factor, _worst(ctx.mass_state, state), None,
        notes=[f"{note} {distance:g} km to waste processing at {factor:g} kgCO2e/tkm"],
    )


def calculate_c3_c4(ctx: MaterialContext) -> list[ModuleResult]:
    if ctx.blocked() or ctx.mass_kg is None:
        return []
    factors = sc.END_OF_LIFE_FACTORS[ctx.end_of_life_route]
    mass = ctx.mass_kg * ctx.total_installations
    route_note = f"{ctx.end_of_life_route.value} route"
    if ctx.eol_route_state != DataState.VERIFIED:
        route_note += " (default scenario for this category, not client-confirmed)"
    results = []
    for module, key in ((LifecycleModule.C3, "c3"), (LifecycleModule.C4, "c4")):
        results.append(ModuleResult(
            module, mass * factors[key], _worst(ctx.mass_state, ctx.eol_route_state), None,
            notes=[f"{route_note} at {factors[key]:g} kgCO2e/kg"],
        ))
    return results


def calculate_module_d(ctx: MaterialContext) -> ModuleResult | None:
    """Benefits beyond the system boundary. Only claimable where the
    end-of-life route actually recovers material, and always reported
    separately from the A-C total."""
    if ctx.blocked() or ctx.mass_kg is None:
        return None
    if ctx.end_of_life_route not in (EndOfLifeRoute.RECYCLING, EndOfLifeRoute.REUSE):
        return None
    benefit = sc.lookup(sc.MODULE_D_BENEFIT_KG_PER_KG, ctx.category)
    mass = ctx.mass_kg * ctx.total_installations
    return ModuleResult(
        LifecycleModule.D, mass * benefit, DataState.PROXY, None,
        notes=[f"default scenario net benefit {benefit:g} kgCO2e/kg on the "
               f"{ctx.end_of_life_route.value} route -- reported separately, "
               "never netted off the A-C total"],
    )


# ---------------------------------------------------------------- helpers

def resolve_mass_kg(
    material: MaterialInput,
    epd_density_kg_m3: float | None = None,
) -> tuple[float | None, DataState, str | None]:
    """Best-effort mass basis for the mass-driven modules (A4, A5, C, D).

    Density is taken from the client if supplied, otherwise from the
    selected EPD's own declared density -- which is a *sourced* value, not a
    guess, and is therefore permitted. If neither exists, this returns
    (None, ..., reason) rather than inventing a density; the caller must
    then disclose that those modules were not calculated (see
    `blocked_mass_modules_note`) rather than dropping them silently.
    """
    qty = material.quantity
    if qty.value is None:
        return None, DataState.MISSING_CRITICAL, "quantity not supplied"

    density = _field(material, "density_kg_m3")
    thickness = _field(material, "thickness_mm")

    if density.is_available:
        density_value, density_state = float(density.value), density.state
        density_source = "client-supplied density"
    elif epd_density_kg_m3 is not None:
        density_value, density_state = epd_density_kg_m3, DataState.ESTIMATED
        density_source = "density declared by the selected EPD"
    else:
        density_value, density_state, density_source = None, DataState.MISSING_CRITICAL, None

    try:
        mass = convert_quantity(
            qty.value, qty.unit or "", "kg",
            density_kg_m3=density_value,
            thickness_mm=thickness.value if thickness.is_available else None,
        )
    except (MissingConversionData, NoConversionPath) as exc:
        return None, DataState.MISSING_CRITICAL, str(exc)

    states = [qty.state]
    if density_source:
        states.append(density_state)
    if thickness.is_available:
        states.append(thickness.state)
    return mass, _worst(*states), density_source


def blocked_mass_modules_note(reason: str) -> ModuleResult:
    """A single explicit marker that the mass-driven modules could not be
    calculated. Emitted instead of silently omitting A4/A5/C/D, so the gap
    shows up in QA, in the confidence score, and in the report rather than
    looking like a genuine zero."""
    return ModuleResult(
        LifecycleModule.C1, 0.0, DataState.MISSING_CRITICAL, None,
        notes=[f"mass basis unavailable ({reason}) -- transport (A4), construction waste (A5), "
               "end of life (C1-C4) and module D were NOT calculated for this item. "
               "These are omissions, not zeros."],
    )


def resolve_service_life(material: MaterialInput) -> tuple[float, DataState, str]:
    f = _field(material, "service_life_years")
    if f.is_available:
        return float(f.value), f.state, "client-supplied service life"
    years = sc.lookup(sc.DEFAULT_SERVICE_LIFE_YEARS, material.category)
    return years, DataState.ESTIMATED, f"default scenario service life {years:g}yr"


def resolve_end_of_life_route(material: MaterialInput) -> tuple[EndOfLifeRoute, DataState]:
    f = _field(material, "end_of_life_route")
    if f.is_available:
        try:
            return EndOfLifeRoute(str(f.value).lower()), f.state
        except ValueError:
            pass
    return sc.lookup(sc.DEFAULT_END_OF_LIFE_ROUTE, material.category), DataState.PROXY


def build_material_result(material: MaterialInput, module_results: list[ModuleResult]) -> MaterialResult:
    return MaterialResult(material.id, material.name, [r for r in module_results if r is not None])
