"""Default scenarios and secondary factors, all explicitly labelled.

Every value here is a *disclosed default scenario*, never a silent
assumption: whenever the calculation engine falls back to one of these, the
resulting ModuleResult is marked PROXY or ESTIMATED and carries a note
naming the scenario used. Spec section 20's hierarchy applies throughout:

    Known project data -> project-specific scenario -> default scenario -> proxy

A production deployment would version these alongside the EPD datasets and
source them from the applicable RICS/national dataset rather than a module
constant. They are kept together here so an assessor can see, in one place,
every non-EPD number the engine is capable of using.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import EndOfLifeRoute

# --- A4 / C2 transport -------------------------------------------------
TRANSPORT_FACTORS_KG_PER_TKM: dict[str, float] = {
    "road": 0.062,
    "rail": 0.028,
    "sea": 0.008,
    "air": 0.602,
}
DEFAULT_TRANSPORT_MODE = "road"
DEFAULT_A4_DISTANCE_KM = 50.0
DEFAULT_C2_DISTANCE_KM = 30.0

# --- A5 construction ---------------------------------------------------
# Fraction of delivered material that becomes construction waste. Wastage
# carbon = wasted mass x (A1-A3 + A4 + C disposal) for the wasted portion.
DEFAULT_WASTAGE_RATE: dict[str, float] = {
    "concrete": 0.05,
    "steel": 0.02,
    "insulation": 0.10,
    "glazing": 0.05,
    "facade": 0.05,
    "mep": 0.03,
    "default": 0.05,
}
# Site activities (plant, temporary works, site energy) as kgCO2e per m2 GIA.
DEFAULT_SITE_ACTIVITY_KG_PER_M2_GIA = 12.0

# --- B1 in-use ---------------------------------------------------------
# Refrigerant GWP (AR5 100-year, illustrative subset).
REFRIGERANT_GWP: dict[str, float] = {
    "R32": 675.0,
    "R410A": 2088.0,
    "R134a": 1430.0,
    "R404A": 3922.0,
    "R290": 3.0,
    "R744": 1.0,
    "R1234ze": 7.0,
}
DEFAULT_REFRIGERANT_LEAKAGE_PCT_PER_YEAR = 0.02
DEFAULT_REFRIGERANT_END_OF_LIFE_LOSS_PCT = 0.15

# --- B2/B3 maintenance and repair --------------------------------------
# Annual maintenance carbon as a fraction of the item's A1-A3, per year.
DEFAULT_MAINTENANCE_RATE_PER_YEAR: dict[str, float] = {
    "mep": 0.010,
    "facade": 0.004,
    "glazing": 0.003,
    "default": 0.002,
}
# Repair as a fraction of A1-A3 across the whole study period.
DEFAULT_REPAIR_FRACTION_OF_A1A3: dict[str, float] = {
    "mep": 0.10,
    "facade": 0.06,
    "default": 0.03,
}

# --- Service lives (years) ---------------------------------------------
# Used only when the client has not supplied one, and always disclosed.
DEFAULT_SERVICE_LIFE_YEARS: dict[str, float] = {
    "concrete": 120.0,
    "steel": 120.0,
    "insulation": 40.0,
    "glazing": 35.0,
    "facade": 40.0,
    "mep": 20.0,
    "default": 60.0,
}

# --- C1 deconstruction -------------------------------------------------
# kgCO2e per kg of material demolished/deconstructed.
DEFAULT_C1_KG_PER_KG = 0.0034

# --- C3/C4 processing and disposal (kgCO2e per kg) ---------------------
END_OF_LIFE_FACTORS: dict[EndOfLifeRoute, dict[str, float]] = {
    EndOfLifeRoute.LANDFILL: {"c3": 0.0, "c4": 0.013},
    EndOfLifeRoute.INCINERATION: {"c3": 0.0, "c4": 0.021},
    EndOfLifeRoute.INCINERATION_WITH_RECOVERY: {"c3": 0.021, "c4": 0.0},
    EndOfLifeRoute.RECYCLING: {"c3": 0.013, "c4": 0.0},
    EndOfLifeRoute.REUSE: {"c3": 0.005, "c4": 0.0},
}

# Default end-of-life route by material category.
DEFAULT_END_OF_LIFE_ROUTE: dict[str, EndOfLifeRoute] = {
    "concrete": EndOfLifeRoute.RECYCLING,
    "steel": EndOfLifeRoute.RECYCLING,
    "insulation": EndOfLifeRoute.LANDFILL,
    "glazing": EndOfLifeRoute.LANDFILL,
    "facade": EndOfLifeRoute.RECYCLING,
    "mep": EndOfLifeRoute.RECYCLING,
    "default": EndOfLifeRoute.LANDFILL,
}

# --- Module D ----------------------------------------------------------
# Net benefit beyond the system boundary, kgCO2e per kg recovered. Negative
# = avoided burden. Only claimable on recycling/reuse routes, and reported
# strictly separately from A-C.
MODULE_D_BENEFIT_KG_PER_KG: dict[str, float] = {
    "steel": -0.68,
    "concrete": -0.005,
    "facade": -0.20,
    "default": -0.02,
}

# --- B7 water ----------------------------------------------------------
DEFAULT_WATER_FACTOR_KG_PER_M3 = 0.34


@dataclass(frozen=True)
class ScenarioNote:
    """Records which tier of spec section 20's hierarchy a value came from."""

    parameter: str
    tier: str  # "project" | "default_scenario" | "proxy"
    detail: str

    def __str__(self) -> str:
        return f"{self.parameter}: {self.tier} ({self.detail})"


def lookup(table: dict, category: str, fallback_key: str = "default"):
    return table.get(category, table.get(fallback_key))
