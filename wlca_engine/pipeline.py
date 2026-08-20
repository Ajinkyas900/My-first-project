"""Orchestrates the full workflow end to end:

CLIENT DATA -> COMPLETENESS CHECK -> MATERIAL MAPPING (assumed done upstream)
-> EPD SELECTION -> UNIT CONVERSION -> DETERMINISTIC A-D CALCULATION -> QA
-> CONFIDENCE -> HOTSPOTS -> DECARBONISATION -> DATA REQUESTS for the next round

MEP items branch to their own engine (`mep.py`) rather than sharing the
material path, per spec section 19.

Calling `run()` again on the same project (after the client answers a round
of DataRequests, i.e. fields on the Project's materials get updated in
place) produces a new, higher Assessment version; diff it against the
previous one via AssessmentStore.diff() to get the "why did the number
change" narrative from spec section 33.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import scenarios as sc
from .calculation import (
    MaterialContext,
    blocked_mass_modules_note,
    build_material_result,
    calculate_a1_a3,
    calculate_a4,
    calculate_a5,
    calculate_a5_site,
    calculate_b1_refrigerant,
    calculate_b2_maintenance,
    calculate_b3_repair,
    calculate_b4_replacement,
    calculate_b6_operational_energy,
    calculate_b7_water,
    calculate_c1_deconstruction,
    calculate_c2_transport,
    calculate_c3_c4,
    calculate_module_d,
    resolve_end_of_life_route,
    resolve_mass_kg,
    resolve_service_life,
)
from .confidence import DefensibilityResult, compute_defensibility
from .decarbonisation import Recommendation, recommend_for_hotspots
from .epd_repository import EPDRepository, SelectionResult
from .hotspot import Hotspot, analyse_hotspots
from .materiality import missing_quantity_is_always_critical
from .mep import (
    MEPEvidence,
    MEPEvidenceTier,
    calculate_mep_a1_a3,
    mep_data_requests_needed,
    mep_service_life,
)
from .models import (
    Assessment,
    DataState,
    LifecycleModule,
    MaterialInput,
    MaterialResult,
    ModuleResult,
    Priority,
    Project,
)
from .qa import QAReport, run_qa
from .request_engine import DataRequest, build_data_request, decide_field, rank_requests_into_rounds
from .versioning import AssessmentStore, ChangeSummary

ENGINE_VERSION = "0.2.0"

# Synthetic material id used for project-level modules (B6, B7, A5 site
# activity) that belong to the building rather than any one line item.
PROJECT_LEVEL_ID = "*project*"

# Fields the request engine evaluates per category, beyond quantity (which
# is always evaluated). Mirrors materiality.FIELD_SENSITIVITY keys.
SOFT_FIELDS_BY_CATEGORY: dict[str, list[str]] = {
    "concrete": ["manufacturer_epd", "grade", "supplier", "transport_distance_km",
                 "wastage_rate", "service_life_years", "end_of_life_route"],
    "steel": ["manufacturer_epd", "recycled_content_pct", "grade", "transport_distance_km",
              "wastage_rate", "service_life_years", "end_of_life_route"],
    "insulation": ["manufacturer_epd", "density_kg_m3", "thickness_mm",
                   "transport_distance_km", "service_life_years"],
    "glazing": ["manufacturer_epd", "coating_type", "transport_distance_km", "service_life_years"],
    "facade": ["manufacturer_epd", "system_type", "transport_distance_km", "service_life_years"],
    "mep": ["manufacturer_epd", "equipment_mass_kg", "material_composition",
            "refrigerant_type", "refrigerant_charge_kg", "service_life_years"],
    "default": ["manufacturer_epd", "supplier", "transport_distance_km", "wastage_rate"],
}

# Whether an approved proxy/default-scenario value exists for a field when
# the client hasn't supplied it. False forces an ASK rather than a silent
# substitution (spec Failures #2/#5/#7: density, thickness, refrigerant type,
# energy model and equipment mass cannot be defaulted without risking a
# physically wrong result).
PROXY_AVAILABLE_FIELDS: dict[str, bool] = {
    "grade": True,
    "supplier": True,
    "recycled_content_pct": True,
    "transport_distance_km": True,
    "wastage_rate": True,
    "service_life_years": True,
    "end_of_life_route": True,
    "coating_type": True,
    "system_type": True,
    "material_composition": True,
    "density_kg_m3": False,
    "thickness_mm": False,
    "refrigerant_type": False,
    "refrigerant_charge_kg": False,
    "energy_model": False,
    "equipment_mass_kg": False,
}


@dataclass
class PipelineResult:
    assessment: Assessment
    qa_report: QAReport
    defensibility: DefensibilityResult
    hotspots: list[Hotspot]
    project_level_requests: list[DataRequest]
    data_requests: list[DataRequest]
    recommendations: list[Recommendation]
    change_summary: ChangeSummary | None = None
    mep_evidence: dict[str, MEPEvidence] = field(default_factory=dict)
    epd_selections: dict[str, SelectionResult] = field(default_factory=dict)


# ------------------------------------------------------- completeness

def _project_level_completeness(project: Project) -> list[DataRequest]:
    requests: list[DataRequest] = []
    for f in project.project_level_fields():
        if not f.is_available:
            requests.append(DataRequest(
                material_id=PROJECT_LEVEL_ID,
                field_name=f.name,
                priority=Priority.CRITICAL,
                question=f"RICS-required project declaration '{f.name.replace('_', ' ')}' is missing. "
                          "Please confirm before a WLCA baseline can be issued.",
                materiality_estimate_pct=100.0,
                round_number=1,
                rationale="RICS requires location, GIA, phase, reference study period and scope "
                          "to be declared for any WLCA output",
            ))

    # B6 is usually the single largest whole-life contributor, so a missing
    # energy model is raised as a critical request rather than quietly
    # dropping the module.
    if not project.annual_energy_kwh.is_available:
        requests.append(DataRequest(
            material_id=PROJECT_LEVEL_ID,
            field_name="annual_energy_kwh",
            priority=Priority.CRITICAL,
            question="No energy model or metered consumption has been supplied, so B6 "
                     "operational carbon is not calculated. Over a 60-year study period B6 is "
                     "typically the largest single contributor to whole life carbon -- please "
                     "provide modelled or benchmarked annual energy use (kWh/yr).",
            materiality_estimate_pct=100.0,
            round_number=1,
            rationale="B6 omitted entirely; whole life total is understated until supplied",
        ))
    elif not project.grid_factor_kg_per_kwh.is_available:
        requests.append(DataRequest(
            material_id=PROJECT_LEVEL_ID,
            field_name="grid_factor_kg_per_kwh",
            priority=Priority.CRITICAL,
            question="Annual energy use was supplied but no grid carbon factor for the project "
                     "location. Please confirm the applicable grid factor (kgCO2e/kWh) and, if "
                     "available, a decarbonisation trajectory -- B6 cannot be calculated without it.",
            materiality_estimate_pct=100.0,
            round_number=1,
            rationale="no source, no factor -- B6 blocked rather than assumed",
        ))
    return requests


# --------------------------------------------------------- calculation

def _epd_state_for_selection(material: MaterialInput, selection: SelectionResult) -> DataState:
    if selection.selected is None:
        return DataState.MISSING_CRITICAL
    if selection.selected.is_generic or selection.needs_human_approval:
        return DataState.PROXY
    manufacturer_field = material.get("manufacturer_epd")
    return DataState.VERIFIED if manufacturer_field.state == DataState.VERIFIED else DataState.ESTIMATED


def _calculate_material(
    material: MaterialInput,
    project: Project,
    epd_repo: EPDRepository,
    mep_evidence: dict[str, MEPEvidence],
    epd_selections: dict[str, SelectionResult],
) -> MaterialResult:
    # A missing quantity blocks this item and only this item.
    if missing_quantity_is_always_critical(material.quantity):
        decision = decide_field(material, material.quantity, 0.0, proxy_available=False)
        return build_material_result(material, [
            ModuleResult(LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, None,
                         notes=[decision.rationale])
        ])

    rsp = project.reference_study_period_years
    rsp_years = float(rsp.value) if rsp.is_available else 60.0

    selection = epd_repo.select_factor(
        material,
        required_product_family=material.category,
        required_country=project.location.value or "unknown",
        required_manufacturer=material.get("manufacturer_epd").value,
    )
    epd_selections[material.id] = selection

    # --- MEP takes its own path (spec section 19) ---
    if material.category == "mep":
        a1a3, evidence = calculate_mep_a1_a3(material, selection)
        mep_evidence[material.id] = evidence
        service_life, sl_state, _ = mep_service_life(material)
        mass_field = material.get("equipment_mass_kg")
        count = material.quantity.value or 1
        mass_kg = float(mass_field.value) * count if mass_field.is_available else None
        mass_state = mass_field.state if mass_field.is_available else DataState.MISSING_CRITICAL
    else:
        a1a3 = calculate_a1_a3(material, selection, _epd_state_for_selection(material, selection))
        service_life, sl_state, _ = resolve_service_life(material)
        epd_density = selection.selected.density_kg_per_m3 if selection.selected else None
        mass_kg, mass_state, mass_note = resolve_mass_kg(material, epd_density_kg_m3=epd_density)

    eol_route, eol_state = resolve_end_of_life_route(material)
    ctx = MaterialContext(
        material=material,
        mass_kg=mass_kg,
        mass_state=mass_state,
        mass_note=None,
        a1a3=a1a3,
        service_life_years=service_life,
        service_life_state=sl_state,
        end_of_life_route=eol_route,
        eol_route_state=eol_state,
        rsp_years=rsp_years,
    )

    gia = project.gia_m2
    modules: list[ModuleResult | None] = [
        a1a3,
        calculate_a4(ctx),
        calculate_a5(ctx, gia.value if gia.is_available else None, gia.state),
        calculate_b1_refrigerant(ctx),
        calculate_b2_maintenance(ctx),
        calculate_b3_repair(ctx),
        calculate_b4_replacement(ctx),
        calculate_c1_deconstruction(ctx),
        calculate_c2_transport(ctx),
        calculate_module_d(ctx),
    ]
    modules.extend(calculate_c3_c4(ctx))

    # If no defensible mass basis exists, the mass-driven modules were all
    # skipped. Disclose that explicitly rather than letting them look like
    # genuine zeros.
    if mass_kg is None and not ctx.blocked():
        reason = "no client density and none declared by the selected EPD"
        modules.append(blocked_mass_modules_note(reason))

    return build_material_result(material, [m for m in modules if m is not None])


def _project_level_material_result(project: Project) -> MaterialResult:
    """B6, B7 and A5 site activity belong to the building, not to any single
    line item, so they are carried as one synthetic material."""
    rsp = project.reference_study_period_years
    rsp_years = float(rsp.value) if rsp.is_available else 60.0
    gia = project.gia_m2

    energy = project.annual_energy_kwh
    grid = project.grid_factor_kg_per_kwh
    decarb = project.grid_decarbonisation_pct_per_year
    water = project.annual_water_m3

    modules = [
        calculate_a5_site(gia.value if gia.is_available else None, gia.state),
        calculate_b6_operational_energy(
            energy.value if energy.is_available else None, energy.state,
            grid.value if grid.is_available else None, grid.state,
            rsp_years,
            float(decarb.value) if decarb.is_available else None,
        ),
        calculate_b7_water(
            water.value if water.is_available else None, water.state, rsp_years,
        ),
    ]
    return MaterialResult(PROJECT_LEVEL_ID, "Project-level (site, operational energy & water)",
                          [m for m in modules if m is not None])


# ------------------------------------------------------- data requests

def _generate_soft_field_requests(
    project: Project,
    epd_repo: EPDRepository,
    share_by_material_id: dict[str, float],
    mep_evidence: dict[str, MEPEvidence],
    blocked_material_ids: set[str],
) -> list[DataRequest]:
    requests: list[DataRequest] = []
    for material in project.materials:
        share = share_by_material_id.get(material.id, 0.0)

        if material.category == "mep" and material.id in mep_evidence:
            # MEP asks for the *next tier of evidence*, not a generic list.
            fields = mep_data_requests_needed(material, mep_evidence[material.id])
        else:
            fields = SOFT_FIELDS_BY_CATEGORY.get(
                material.category, SOFT_FIELDS_BY_CATEGORY["default"]
            )

        # A blocked item contributes 0 kgCO2e, so its computed share is 0 and
        # the materiality test would rate every field immaterial -- meaning it
        # could never ask for the data that would unblock it. Its true share
        # is unknowable until it is unblocked, so treat the unblocking fields
        # as critical outright.
        is_blocked = material.id in blocked_material_ids

        for field_name in fields:
            data_field = material.get(field_name)
            if field_name == "manufacturer_epd":
                proxy_available = epd_repo.has_generic_proxy(material.category)
            else:
                proxy_available = PROXY_AVAILABLE_FIELDS.get(field_name, True)

            if is_blocked and not data_field.is_available and not proxy_available:
                requests.append(DataRequest(
                    material_id=material.id,
                    field_name=field_name,
                    priority=Priority.CRITICAL,
                    question=_blocked_question(material, field_name),
                    # Ranked above ordinary criticals: an item excluded from
                    # the total is a bigger hole than a factor being 20% off.
                    materiality_estimate_pct=100.0,
                    round_number=0,
                    rationale="item is excluded from the assessment entirely until this "
                              "field is supplied; its true contribution is unknown",
                ))
                continue

            decision = decide_field(material, data_field, share, proxy_available)
            if decision.ask:
                requests.append(build_data_request(material, decision))
    return requests


def _blocked_question(material: MaterialInput, field_name: str) -> str:
    readable = field_name.replace("_", " ")
    return (
        f"{material.name} is currently EXCLUDED from the assessment because '{readable}' "
        "is missing, so its carbon is reported as not-calculated rather than as zero. "
        f"Please provide {readable} -- until then the whole life total understates the "
        "project by an unknown amount."
    )


# ------------------------------------------------------------------ run

def run(
    project: Project,
    epd_repo: EPDRepository,
    store: AssessmentStore,
    change_reason: str = "initial baseline",
    requests_per_round: int = 10,
) -> PipelineResult:
    project_requests = _project_level_completeness(project)

    mep_evidence: dict[str, MEPEvidence] = {}
    epd_selections: dict[str, SelectionResult] = {}
    material_results = [
        _calculate_material(m, project, epd_repo, mep_evidence, epd_selections)
        for m in project.materials
    ]
    project_result = _project_level_material_result(project)
    if project_result.module_results:
        material_results.append(project_result)

    previous = store.latest(project.id)
    assessment = Assessment(
        project_id=project.id,
        version=store.next_version(project.id),
        created_at=datetime.now(timezone.utc),
        material_results=material_results,
        engine_version=ENGINE_VERSION,
        parent_version=previous.version if previous else None,
        change_reason=change_reason,
    )
    store.add(assessment)

    qa_report = run_qa(assessment)
    defensibility = compute_defensibility(assessment)

    category_by_id = {m.id: m.category for m in project.materials}
    hotspots = analyse_hotspots(assessment, category_by_id)
    share_by_id = {h.material_id: h.pct_of_total for h in hotspots}

    blocked_ids = {
        m.material_id
        for m in assessment.material_results
        if any(r.module is LifecycleModule.A1_A3 and r.data_state is DataState.MISSING_CRITICAL
               for r in m.module_results)
    }
    soft_requests = _generate_soft_field_requests(
        project, epd_repo, share_by_id, mep_evidence, blocked_ids,
    )
    ranked_requests = rank_requests_into_rounds(soft_requests, per_round=requests_per_round)

    confidence_by_id = {
        m.material_id: m.worst_data_state.confidence_weight for m in assessment.material_results
    }
    recommendations = recommend_for_hotspots(hotspots, category_by_id, confidence_by_id)

    change_summary = store.diff(previous, assessment, change_reason) if previous else None

    return PipelineResult(
        assessment=assessment,
        qa_report=qa_report,
        defensibility=defensibility,
        hotspots=hotspots,
        project_level_requests=project_requests,
        data_requests=ranked_requests,
        recommendations=recommendations,
        change_summary=change_summary,
        mep_evidence=mep_evidence,
        epd_selections=epd_selections,
    )
