"""Materiality / Value-of-Information testing.

This is the core differentiator described in the spec: instead of
"missing data -> use default", every missing field is scored for how much
it could plausibly move the project's total WLCA result before deciding
whether to ask the client, fall back to a proxy, or silently use an
approved default.

The sensitivity tables below are engineering estimates of "how much could
this field change *this material's own* emissions factor" -- they are the
kind of thing a real deployment would calibrate from the golden test set
(spec section 39), not values in an EPD.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import DataField, MaterialInput, Priority

# How much a missing field could plausibly swing the *material's own*
# factor, expressed as a fraction (0.20 = up to +/-20%).
FIELD_SENSITIVITY: dict[str, dict[str, float]] = {
    "concrete": {
        "grade": 0.20,
        "manufacturer_epd": 0.20,
        "supplier": 0.06,
        "transport_distance_km": 0.05,
        "wastage_rate": 0.03,
    },
    "steel": {
        "grade": 0.15,
        "recycled_content_pct": 0.25,
        "manufacturer_epd": 0.20,
        "transport_distance_km": 0.05,
        "wastage_rate": 0.02,
    },
    "insulation": {
        "density_kg_m3": 0.15,
        "thickness_mm": 0.15,
        "manufacturer_epd": 0.18,
        "transport_distance_km": 0.04,
    },
    "glazing": {
        "manufacturer_epd": 0.15,
        "coating_type": 0.08,
        "transport_distance_km": 0.04,
    },
    "facade": {
        "manufacturer_epd": 0.18,
        "system_type": 0.12,
        "transport_distance_km": 0.04,
    },
    "mep": {
        "refrigerant_type": 0.30,
        "equipment_mass_kg": 0.20,
        "energy_model": 0.35,
        "manufacturer_epd": 0.15,
        "replacement_interval_years": 0.10,
    },
    "default": {
        "manufacturer_epd": 0.15,
        "supplier": 0.05,
        "transport_distance_km": 0.04,
        "wastage_rate": 0.02,
        "replacement_interval_years": 0.05,
    },
}

# Value-of-information thresholds on *project-level* potential swing.
CRITICAL_THRESHOLD_PCT = 3.0
IMPORTANT_THRESHOLD_PCT = 1.0


def field_sensitivity(category: str, field_name: str) -> float:
    table = FIELD_SENSITIVITY.get(category, FIELD_SENSITIVITY["default"])
    return table.get(field_name, FIELD_SENSITIVITY["default"].get(field_name, 0.02))


@dataclass
class MaterialityResult:
    material_id: str
    field_name: str
    material_share_of_total_pct: float
    field_sensitivity_pct: float
    project_level_swing_pct: float
    priority: Priority

    @property
    def is_material(self) -> bool:
        return self.priority != Priority.NICE_TO_HAVE


def classify_priority(project_level_swing_pct: float) -> Priority:
    if project_level_swing_pct >= CRITICAL_THRESHOLD_PCT:
        return Priority.CRITICAL
    if project_level_swing_pct >= IMPORTANT_THRESHOLD_PCT:
        return Priority.IMPORTANT
    return Priority.NICE_TO_HAVE


def assess_field_materiality(
    material: MaterialInput,
    data_field: DataField,
    material_share_of_total_pct: float,
) -> MaterialityResult:
    """Estimate whether a missing/uncertain field is worth asking about.

    project_level_swing_pct approximates "if we're wrong about this field,
    how many percentage points of the *project total* could that move" --
    the value-of-information question from spec section 10.
    """
    sensitivity = field_sensitivity(material.category, data_field.name)
    swing = material_share_of_total_pct * sensitivity
    return MaterialityResult(
        material_id=material.id,
        field_name=data_field.name,
        material_share_of_total_pct=material_share_of_total_pct,
        field_sensitivity_pct=sensitivity * 100,
        project_level_swing_pct=swing,
        priority=classify_priority(swing),
    )


def missing_quantity_is_always_critical(data_field: DataField) -> bool:
    """A missing quantity can never be estimated away -- there is no
    defensible way to derive a physical quantity the client never gave
    (spec Failure #1 / #10). This always forces a STOP regardless of share."""
    return data_field.name == "quantity" and not data_field.is_available
