"""The Stop / Ask / Proceed engine -- the "brain" of the workflow (spec
section 43).

For every required field on every material:

    DATA AVAILABLE?
        YES -> VALIDATE
        NO  -> MATERIALITY TEST
                LOW  -> FALLBACK -> continue, disclosed
                HIGH -> CAN PROXY?
                            YES -> PROXY + FLAG -> continue
                            NO  -> ASK CLIENT -> flag critical uncertainty,
                                                  continue with the rest of
                                                  the project (spec Failure #12:
                                                  one missing answer never
                                                  stops the whole assessment)

Requests are generated with specific, useful wording (spec section 5) and
released to the client in priority-ranked rounds rather than all at once
(spec sections 7-8, "progressive data collection").
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .materiality import IMPORTANT_THRESHOLD_PCT, assess_field_materiality, missing_quantity_is_always_critical
from .models import DataField, DataRequest, DataState, MaterialInput, Priority

FALLBACK_ESTIMATE_PENALTY_NOTE = "no client data supplied; approved default used and disclosed"


class FieldOutcome(str, Enum):
    VALIDATE = "validate"    # supplied -> use as-is
    FALLBACK = "fallback"    # low materiality -> silent approved default, no ask
    PROXY = "proxy"          # material, proxy available -> use proxy meanwhile, ask anyway
    BLOCKED = "blocked"      # material, no proxy (or quantity itself) -> calc blocked, ask


@dataclass
class FieldDecision:
    material_id: str
    field_name: str
    outcome: FieldOutcome
    resulting_state: DataState
    rationale: str
    project_level_swing_pct: float = 0.0
    ask: bool = False
    priority: Priority | None = None


# Specific, non-generic question templates. Falls back to a generic-but-still
# targeted template when no (category, field) template exists.
_QUESTION_TEMPLATES: dict[tuple[str, str], str] = {
    ("concrete", "manufacturer_epd"): (
        "We have identified {material} ({qty}) as a high-impact material, "
        "representing an estimated {share:.0f}% of the project total. To "
        "improve the accuracy of A1-A3, please provide the concrete "
        "grade/mix specification and manufacturer/supplier if known, or a "
        "product EPD if available."
    ),
    ("concrete", "grade"): (
        "Please confirm the concrete grade/mix specification for {material} "
        "({qty}) -- this materially affects the A1-A3 factor for this item."
    ),
    ("steel", "manufacturer_epd"): (
        "{material} ({qty}) is a significant contributor to embodied carbon. "
        "Please provide the mill/manufacturer and, if available, a "
        "product-specific EPD -- recycled content in particular can move "
        "this factor by up to 25%."
    ),
    ("steel", "recycled_content_pct"): (
        "Please provide the recycled content (%) for {material} ({qty}) -- "
        "this is one of the largest drivers of uncertainty in steel factors."
    ),
    ("insulation", "density_kg_m3"): (
        "The declared unit for available insulation EPDs is mass-based "
        "(kgCO2e/kg), but {material} is specified by area/volume. Please "
        "provide the product density (kg/m3) so the quantity can be "
        "converted without guessing."
    ),
    ("insulation", "thickness_mm"): (
        "Please provide the installed thickness (mm) for {material} -- "
        "required to convert the declared area to the mass basis used by "
        "the EPD."
    ),
    ("mep", "refrigerant_type"): (
        "{material} refrigerant type and charge are not yet confirmed. "
        "Refrigerant selection can be one of the largest single swings in "
        "MEP embodied + operational carbon -- please provide the "
        "refrigerant type and charge (kg), or the manufacturer datasheet."
    ),
    ("mep", "energy_model"): (
        "An energy model / load schedule has not been supplied for {material}. "
        "Without it, B6 operational carbon cannot be calculated from project "
        "data and a benchmark proxy will be used instead. Please provide the "
        "energy model or metered/benchmarked consumption if available."
    ),
}

_GENERIC_TEMPLATE = (
    "Please provide {field} for {material} ({qty}). This is estimated to "
    "affect the project total by up to {share:.1f}% and is currently "
    "blocking a defensible A1-A3 figure for this item."
)

_IMPORTANT_TEMPLATE = (
    "Providing {field} for {material} ({qty}) would improve confidence in "
    "this line (estimated project-level effect up to {share:.1f}%). A proxy "
    "value is being used in the meantime and is disclosed in the report."
)


def _format_question(material: MaterialInput, field_name: str, share: float, critical: bool) -> str:
    key = (material.category, field_name)
    qty = material.quantity.value
    unit = material.quantity.unit or ""
    qty_str = f"{qty:g} {unit}".strip() if qty is not None else "quantity unconfirmed"
    template = _QUESTION_TEMPLATES.get(key)
    if template:
        return template.format(material=material.name, qty=qty_str, share=share)
    template = _GENERIC_TEMPLATE if critical else _IMPORTANT_TEMPLATE
    return template.format(field=field_name.replace("_", " "), material=material.name, qty=qty_str, share=share)


def decide_field(
    material: MaterialInput,
    data_field: DataField,
    material_share_of_total_pct: float,
    proxy_available: bool,
) -> FieldDecision:
    if data_field.is_available:
        return FieldDecision(
            material.id, data_field.name, FieldOutcome.VALIDATE, data_field.state,
            "value supplied and validated",
        )

    if missing_quantity_is_always_critical(data_field):
        return FieldDecision(
            material.id, data_field.name, FieldOutcome.BLOCKED, DataState.MISSING_CRITICAL,
            "quantity is foundational -- it cannot be derived from cost or narrative alone "
            "(spec Failure #1/#10); calculation for this item is blocked until supplied",
            project_level_swing_pct=material_share_of_total_pct,
            ask=True, priority=Priority.CRITICAL,
        )

    materiality = assess_field_materiality(material, data_field, material_share_of_total_pct)

    if materiality.priority == Priority.NICE_TO_HAVE:
        return FieldDecision(
            material.id, data_field.name, FieldOutcome.FALLBACK, DataState.ESTIMATED,
            f"estimated project-level effect {materiality.project_level_swing_pct:.2f}% "
            f"< {IMPORTANT_THRESHOLD_PCT:.0f}% materiality threshold; {FALLBACK_ESTIMATE_PENALTY_NOTE}",
            project_level_swing_pct=materiality.project_level_swing_pct,
            ask=False,
        )

    # Materiality is IMPORTANT or CRITICAL: always ask, regardless of whether
    # an interim proxy exists -- a proxy makes the calculation proceed, it
    # does not make the question go away (spec section 9's worked example:
    # the system uses the generic factor *and* asks for the EPD).
    if proxy_available:
        return FieldDecision(
            material.id, data_field.name, FieldOutcome.PROXY, DataState.PROXY,
            f"materiality {materiality.project_level_swing_pct:.2f}% warrants asking; "
            "approved substitute dataset used meanwhile, confidence penalty applied",
            project_level_swing_pct=materiality.project_level_swing_pct,
            ask=True, priority=materiality.priority,
        )

    return FieldDecision(
        material.id, data_field.name, FieldOutcome.BLOCKED, DataState.MISSING_CRITICAL,
        f"materiality {materiality.project_level_swing_pct:.2f}%, no approved proxy available; "
        "client input requested, flagged as critical uncertainty rather than blocking the whole project",
        project_level_swing_pct=materiality.project_level_swing_pct,
        ask=True, priority=materiality.priority,
    )


def build_data_request(material: MaterialInput, decision: FieldDecision) -> DataRequest:
    priority = decision.priority or Priority.IMPORTANT
    critical = priority == Priority.CRITICAL
    question = _format_question(material, decision.field_name, decision.project_level_swing_pct, critical)
    return DataRequest(
        material_id=material.id,
        field_name=decision.field_name,
        priority=priority,
        question=question,
        materiality_estimate_pct=decision.project_level_swing_pct,
        round_number=0,  # assigned by rank_requests_into_rounds
        rationale=decision.rationale,
    )


def rank_requests_into_rounds(requests: list[DataRequest], per_round: int = 10) -> list[DataRequest]:
    """Progressive data collection (spec section 7): ask for the highest-
    impact missing inputs first, in bounded rounds, rather than a giant
    upfront form."""
    ranked = sorted(requests, key=lambda r: r.materiality_estimate_pct, reverse=True)
    for i, r in enumerate(ranked):
        r.round_number = (i // per_round) + 1
    return ranked
