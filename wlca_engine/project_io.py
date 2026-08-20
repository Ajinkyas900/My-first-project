"""Load and save projects, answers and results as JSON.

This is the boundary between the engine and the person running it. A
project file is plain JSON so an assessor can fill it in by hand, generate
it from a BoQ export, or round-trip it between assessment rounds.

Field values are given as either a bare value (treated as VERIFIED,
client-supplied) or an object {"value": ..., "state": ..., "source": ...}
when the assessor wants to record that something is an estimate rather than
confirmed. That distinction is the whole point of the four data states, so
the file format makes it expressible without forcing it on every field.
"""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from .models import DataField, DataState, LifecycleModule, MaterialInput, Project

# Fields that live on Project itself rather than in a material.
_PROJECT_SCALAR_FIELDS = [
    "location", "gia_m2", "phase", "reference_study_period_years", "scope",
    "building_type", "annual_energy_kwh", "grid_factor_kg_per_kwh",
    "grid_decarbonisation_pct_per_year", "annual_water_m3",
]


class ProjectFileError(Exception):
    """Raised for a malformed project file, with a message aimed at the
    person editing the JSON rather than at a developer."""


def _parse_field(name: str, raw: Any, unit: str | None = None) -> DataField:
    """Accept either a bare value or a {value, state, source} object."""
    if raw is None:
        return DataField(name)
    if isinstance(raw, dict):
        value = raw.get("value")
        state_name = str(raw.get("state", "verified")).lower()
        try:
            state = DataState(state_name)
        except ValueError:
            valid = ", ".join(s.value for s in DataState)
            raise ProjectFileError(
                f"field '{name}' has unknown state '{state_name}'. Valid states: {valid}"
            )
        if value is None:
            state = DataState.MISSING_CRITICAL
        return DataField(name, value, raw.get("unit", unit), state, raw.get("source"), raw.get("notes"))
    return DataField(name, raw, unit, DataState.VERIFIED, source="client")


def _parse_material(raw: dict, index: int) -> MaterialInput:
    for required in ("id", "name", "category"):
        if required not in raw:
            raise ProjectFileError(f"material #{index + 1} is missing required key '{required}'")

    qty_raw = raw.get("quantity")
    unit = raw.get("unit")
    if qty_raw is None:
        # A deliberately blank quantity is legitimate -- the engine blocks
        # that item and asks for it, which is the documented behaviour.
        quantity = DataField("quantity", None, unit, DataState.MISSING_CRITICAL)
    else:
        quantity = _parse_field("quantity", qty_raw, unit)
        if quantity.unit is None:
            raise ProjectFileError(
                f"material '{raw['id']}' has a quantity but no unit. Add \"unit\": \"m3\" "
                "(or kg, m2, tonnes) -- the engine will not guess a unit."
            )

    material = MaterialInput(
        id=str(raw["id"]),
        name=str(raw["name"]),
        category=str(raw["category"]).lower(),
        quantity=quantity,
        notes=list(raw.get("notes", [])),
    )
    for key, value in (raw.get("fields") or {}).items():
        material.set(_parse_field(key, value))
    return material


def load_project(path: str | Path) -> Project:
    path = Path(path)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        raise ProjectFileError(f"project file not found: {path}")
    except json.JSONDecodeError as exc:
        raise ProjectFileError(f"{path} is not valid JSON: {exc}")

    if "id" not in raw or "name" not in raw:
        raise ProjectFileError("project file must have 'id' and 'name' at the top level")

    kwargs: dict[str, Any] = {}
    for name in _PROJECT_SCALAR_FIELDS:
        kwargs[name] = _parse_field(name, raw.get(name))

    materials_raw = raw.get("materials")
    if not isinstance(materials_raw, list):
        raise ProjectFileError("project file must have a 'materials' array (it may be empty)")

    seen_ids: set[str] = set()
    materials = []
    for i, m in enumerate(materials_raw):
        material = _parse_material(m, i)
        if material.id in seen_ids:
            raise ProjectFileError(f"duplicate material id '{material.id}' -- ids must be unique")
        seen_ids.add(material.id)
        materials.append(material)

    return Project(
        id=str(raw["id"]),
        name=str(raw["name"]),
        materials=materials,
        currency=raw.get("currency", "INR"),
        **kwargs,
    )


def apply_answers(project: Project, answers_path: str | Path) -> list[str]:
    """Apply a round of client answers to a project, in place.

    Answers file format:

        {
          "mat-concrete": {"grade": "C40/50", "manufacturer_epd": "Supplier X"},
          "*project*":    {"annual_energy_kwh": 2940000}
        }

    Returns a human-readable log of what was applied, so the CLI can show
    the assessor exactly which fields changed before recalculating.
    """
    answers_path = Path(answers_path)
    try:
        raw = json.loads(answers_path.read_text())
    except FileNotFoundError:
        raise ProjectFileError(f"answers file not found: {answers_path}")
    except json.JSONDecodeError as exc:
        raise ProjectFileError(f"{answers_path} is not valid JSON: {exc}")

    by_id = {m.id: m for m in project.materials}
    applied: list[str] = []

    for target_id, fields in raw.items():
        if not isinstance(fields, dict):
            raise ProjectFileError(f"answers for '{target_id}' must be an object of field: value")

        if target_id in ("*project*", "project"):
            for key, value in fields.items():
                if key not in _PROJECT_SCALAR_FIELDS:
                    raise ProjectFileError(
                        f"'{key}' is not a project-level field. Valid: {', '.join(_PROJECT_SCALAR_FIELDS)}"
                    )
                setattr(project, key, _parse_field(key, value))
                applied.append(f"project.{key} = {value!r}")
            continue

        material = by_id.get(target_id)
        if material is None:
            known = ", ".join(sorted(by_id)) or "(none)"
            raise ProjectFileError(
                f"answers reference unknown material id '{target_id}'. Known ids: {known}"
            )
        for key, value in fields.items():
            if key == "quantity":
                material.quantity = _parse_field("quantity", value, material.quantity.unit)
            else:
                material.set(_parse_field(key, value))
            applied.append(f"{target_id}.{key} = {value!r}")

    if not applied:
        raise ProjectFileError("answers file contained no answers")
    return applied


# ------------------------------------------------------------ serialising

def _default(obj: Any):
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    raise TypeError(f"cannot serialise {type(obj).__name__}")


def dump_json(obj: Any, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=_default) + "\n")
    return path


def results_to_dict(project: Project, result) -> dict:
    """A machine-readable snapshot of one assessment version -- the audit
    record that makes the result reproducible six months later."""
    a = result.assessment
    return {
        "project": {"id": project.id, "name": project.name, "currency": project.currency},
        "assessment": {
            "version": a.version,
            "parent_version": a.parent_version,
            "created_at": a.created_at,
            "engine_version": a.engine_version,
            "change_reason": a.change_reason,
        },
        "totals": {
            "whole_life_a_to_c_tco2e": round(a.total_co2e_tonnes, 3),
            "module_d_tco2e": round(a.module_d_co2e_kg / 1000, 3),
            "by_stage_tco2e": {k: round(v / 1000, 3) for k, v in sorted(a.stage_totals_kg().items())},
            "by_module_tco2e": {
                m.value: round(v / 1000, 3) for m, v in a.module_totals_kg().items()
            },
        },
        "defensibility": {
            "score": round(result.defensibility.score, 4),
            "level": result.defensibility.level.value,
            "verified_pct": round(result.defensibility.verified_share_pct, 1),
            "estimated_pct": round(result.defensibility.estimated_share_pct, 1),
            "proxy_pct": round(result.defensibility.proxy_share_pct, 1),
            "missing_pct": round(result.defensibility.missing_share_pct, 1),
            "blocked_modules": result.defensibility.blocked_modules,
        },
        "qa": {
            "passed": result.qa_report.passed,
            "issues": [
                {"severity": i.severity, "material_id": i.material_id, "message": i.message}
                for i in result.qa_report.issues
            ],
        },
        "materials": [
            {
                "material_id": m.material_id,
                "material_name": m.material_name,
                "total_tco2e": round(m.total_co2e_kg / 1000, 3),
                "modules": [
                    {
                        "module": r.module.value,
                        "tco2e": round(r.co2e_kg / 1000, 4),
                        "data_state": r.data_state.value,
                        "epd_dataset_id": r.epd_dataset_id,
                        "notes": r.notes,
                    }
                    for r in m.module_results
                ],
            }
            for m in a.material_results
        ],
        "change_summary": (
            {
                "from_version": result.change_summary.from_version,
                "to_version": result.change_summary.to_version,
                "delta_tco2e": round(result.change_summary.delta_tco2e, 3),
                "delta_pct": round(result.change_summary.delta_pct, 2),
                "reason": result.change_summary.reason,
                "narrative": result.change_summary.narrative(),
            }
            if result.change_summary else None
        ),
    }


def requests_to_dict(result) -> dict:
    """The outbound data requests, plus a pre-filled answers skeleton the
    client can type straight into."""
    all_requests = result.project_level_requests + result.data_requests
    skeleton: dict[str, dict] = {}
    for r in all_requests:
        if r.round_number == 1:
            skeleton.setdefault(r.material_id, {})[r.field_name] = None
    return {
        "rounds": max((r.round_number for r in all_requests), default=0),
        "requests": [
            {
                "round": r.round_number,
                "priority": r.priority.value,
                "material_id": r.material_id,
                "field": r.field_name,
                "estimated_project_effect_pct": round(r.materiality_estimate_pct, 2),
                "question": r.question,
                "rationale": r.rationale,
            }
            for r in all_requests
        ],
        "answers_skeleton_round_1": skeleton,
    }


BLANK_PROJECT_TEMPLATE: dict = {
    "id": "my-project-001",
    "name": "My Project",
    "currency": "INR",
    "location": "India",
    "gia_m2": 10000,
    "phase": "RIBA Stage 3",
    "reference_study_period_years": 60,
    "scope": "A1-A5, B1-B7, C1-C4, D",
    "_comment_operational": (
        "Operational fields drive B6/B7. Leave them out and the engine will "
        "block B6 and raise it as a critical data request rather than inventing "
        "an energy model."
    ),
    "annual_energy_kwh": None,
    "grid_factor_kg_per_kwh": None,
    "grid_decarbonisation_pct_per_year": None,
    "annual_water_m3": None,
    "_comment_materials": (
        "One entry per BoQ line after normalisation. 'category' picks the "
        "calculation path: concrete, steel, insulation, glazing, facade, mep. "
        "A field given as a bare value is treated as client-verified; use "
        "{\"value\": x, \"state\": \"estimated\"} to record an assumption."
    ),
    "materials": [
        {
            "id": "mat-concrete-01",
            "name": "In-situ concrete, superstructure",
            "category": "concrete",
            "quantity": 5000,
            "unit": "m3",
            "fields": {
                "grade": None,
                "manufacturer_epd": None,
                "transport_distance_km": None,
                "wastage_rate": None,
                "service_life_years": None,
                "end_of_life_route": None,
            },
        },
        {
            "id": "mat-mep-01",
            "name": "Chillers",
            "category": "mep",
            "quantity": 4,
            "unit": "item",
            "fields": {
                "mep_subsystem": "chiller",
                "equipment_mass_kg": None,
                "material_composition": None,
                "manufacturer_epd": None,
                "refrigerant_type": None,
                "refrigerant_charge_kg": None,
            },
        },
    ],
}
