"""Orchestrates the full workflow end to end:

CLIENT DATA -> COMPLETENESS CHECK -> MATERIAL MAPPING (assumed done upstream)
-> EPD SELECTION -> UNIT CONVERSION -> DETERMINISTIC CALCULATION -> QA
-> CONFIDENCE -> HOTSPOTS -> DECARBONISATION -> DATA REQUESTS for the next round

Calling `run()` again on the same project (after the client answers a round
of DataRequests, i.e. fields on the Project's materials get updated in
place) produces a new, higher Assessment version; diff it against the
previous one via AssessmentStore.diff() to get the "why did the number
change" narrative from spec section 33.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from .calculation import build_material_result, calculate_a1_a3, calculate_a4_transport, calculate_b_replacement
from .confidence import DefensibilityResult, compute_defensibility
from .decarbonisation import Recommendation, recommend_for_hotspots
from .epd_repository import EPDRepository
from .hotspot import Hotspot, analyse_hotspots
from .materiality import missing_quantity_is_always_critical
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

ENGINE_VERSION = "0.1.0"

# Fields the request engine should evaluate per category, beyond quantity
# (which is always evaluated). Mirrors materiality.FIELD_SENSITIVITY keys.
SOFT_FIELDS_BY_CATEGORY: dict[str, list[str]] = {
    "concrete": ["manufacturer_epd", "grade", "supplier", "transport_distance_km", "wastage_rate"],
    "steel": ["manufacturer_epd", "recycled_content_pct", "grade", "transport_distance_km", "wastage_rate"],
    "insulation": ["manufacturer_epd", "density_kg_m3", "thickness_mm", "transport_distance_km"],
    "glazing": ["manufacturer_epd", "coating_type", "transport_distance_km"],
    "facade": ["manufacturer_epd", "system_type", "transport_distance_km"],
    "mep": ["manufacturer_epd", "refrigerant_type", "equipment_mass_kg", "energy_model", "replacement_interval_years"],
    "default": ["manufacturer_epd", "supplier", "transport_distance_km", "wastage_rate"],
}

# Whether an approved proxy/default-scenario value is considered available
# for a given field when the client hasn't supplied it. False forces the
# field to ASK rather than silently substituting (spec Failures #2/#5/#7:
# density, thickness, refrigerant type, energy model and equipment mass
# cannot be defaulted without risking a wrong physical result).
PROXY_AVAILABLE_FIELDS: dict[str, bool] = {
    "grade": True,
    "supplier": True,
    "recycled_content_pct": True,
    "transport_distance_km": True,
    "wastage_rate": True,
    "replacement_interval_years": True,
    "coating_type": True,
    "system_type": True,
    "density_kg_m3": False,
    "thickness_mm": False,
    "refrigerant_type": False,
    "energy_model": False,
    "equipment_mass_kg": False,
}

DEFAULT_TRANSPORT_DISTANCE_KM = 50.0
DEFAULT_TRANSPORT_MODE = "road"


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


def _project_level_completeness(project: Project) -> list[DataRequest]:
    requests: list[DataRequest] = []
    for f in project.project_level_fields():
        if not f.is_available:
            requests.append(DataRequest(
                material_id="*project*",
                field_name=f.name,
                priority=Priority.CRITICAL,
                question=f"RICS-required project declaration '{f.name.replace('_', ' ')}' is missing. "
                          "Please confirm before a WLCA baseline can be issued.",
                materiality_estimate_pct=100.0,
                round_number=1,
                rationale="RICS requires location, GIA, phase, reference study period and scope "
                          "to be declared for any WLCA output",
            ))
    return requests


def _epd_state_for_selection(material: MaterialInput, selection) -> DataState:
    if selection.selected is None:
        return DataState.MISSING_CRITICAL
    if selection.selected.is_generic or selection.needs_human_approval:
        return DataState.PROXY
    manufacturer_field = material.get("manufacturer_epd")
    return DataState.VERIFIED if manufacturer_field.state == DataState.VERIFIED else DataState.ESTIMATED


def _calculate_material(material: MaterialInput, project: Project, epd_repo: EPDRepository) -> MaterialResult:
    if missing_quantity_is_always_critical(material.quantity):
        quantity_decision = decide_field(material, material.quantity, material_share_of_total_pct=0.0, proxy_available=False)
        blocked = ModuleResult(LifecycleModule.A1_A3, 0.0, DataState.MISSING_CRITICAL, None,
                                notes=[quantity_decision.rationale])
        return build_material_result(material, [blocked])

    required_manufacturer = material.get("manufacturer_epd").value
    selection = epd_repo.select_factor(
        material,
        required_product_family=material.category,
        required_country=project.location.value or "unknown",
        required_manufacturer=required_manufacturer,
    )
    state = _epd_state_for_selection(material, selection)
    a1a3 = calculate_a1_a3(material, selection, state)

    module_results = [a1a3]

    if a1a3.data_state != DataState.MISSING_CRITICAL:
        distance_field = material.get("transport_distance_km")
        density_field = material.get("density_kg_m3")
        try:
            from .unit_conversion import convert_quantity
            mass_kg = convert_quantity(
                material.quantity.value, material.quantity.unit or "", "kg",
                density_kg_m3=density_field.value if density_field.is_available else None,
                thickness_mm=material.get("thickness_mm").value if material.get("thickness_mm").is_available else None,
            )
            distance_value = distance_field.value if distance_field.is_available else DEFAULT_TRANSPORT_DISTANCE_KM
            distance_state = distance_field.state if distance_field.is_available else DataState.PROXY
            a4 = calculate_a4_transport(material, mass_kg, distance_value, DEFAULT_TRANSPORT_MODE, distance_state)
            module_results.append(a4)
        except Exception:
            pass  # no defensible mass basis for this material -- A4 simply not calculated

        service_life_field = material.get("replacement_interval_years")
        rsp_field = project.reference_study_period_years
        if service_life_field.is_available and rsp_field.is_available:
            b = calculate_b_replacement(a1a3, rsp_field.value, service_life_field.value, service_life_field.state)
            module_results.append(b)

    return build_material_result(material, module_results)


def _generate_soft_field_requests(
    project: Project,
    epd_repo: EPDRepository,
    share_by_material_id: dict[str, float],
) -> list[DataRequest]:
    requests: list[DataRequest] = []
    for material in project.materials:
        share = share_by_material_id.get(material.id, 0.0)
        fields = SOFT_FIELDS_BY_CATEGORY.get(material.category, SOFT_FIELDS_BY_CATEGORY["default"])
        for field_name in fields:
            data_field = material.get(field_name)
            if field_name == "manufacturer_epd":
                proxy_available = epd_repo.has_generic_proxy(material.category)
            else:
                proxy_available = PROXY_AVAILABLE_FIELDS.get(field_name, True)
            decision = decide_field(material, data_field, share, proxy_available)
            if decision.ask:
                requests.append(build_data_request(material, decision))
    return requests


def run(
    project: Project,
    epd_repo: EPDRepository,
    store: AssessmentStore,
    change_reason: str = "initial baseline",
    requests_per_round: int = 10,
) -> PipelineResult:
    project_requests = _project_level_completeness(project)

    material_results = [_calculate_material(m, project, epd_repo) for m in project.materials]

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

    soft_requests = _generate_soft_field_requests(project, epd_repo, share_by_id)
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
    )
