"""Core domain models for the WLCA decision engine.

These types are the shared vocabulary every other module (materiality
testing, EPD selection, calculation, QA, confidence scoring, decarbonisation)
is built on. Nothing here performs a calculation or a decision -- it only
represents state.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Optional


class DataState(str, Enum):
    """The four states every required input must be classified into.

    This is the mechanism that stops the engine from silently filling gaps:
    every numeric input carried into a calculation has one of these states
    attached, and the state is what the materiality/confidence engines act on.
    """

    VERIFIED = "verified"              # 🟢 client/source confirmed
    ESTIMATED = "estimated"            # 🟡 reasonable assumption, disclosed
    PROXY = "proxy"                    # 🟠 substitute dataset, confidence penalty
    MISSING_CRITICAL = "missing_critical"  # 🔴 material info unavailable -> stop/ask

    @property
    def confidence_weight(self) -> float:
        return {
            DataState.VERIFIED: 1.0,
            DataState.ESTIMATED: 0.75,
            DataState.PROXY: 0.5,
            DataState.MISSING_CRITICAL: 0.0,
        }[self]


class Priority(str, Enum):
    CRITICAL = "critical"          # could materially change the WLCA result
    IMPORTANT = "important"        # improves confidence
    NICE_TO_HAVE = "nice_to_have"  # doesn't materially affect the decision


class LifecycleModule(str, Enum):
    """RICS whole life carbon modules, kept separate rather than collapsed
    into one number (see spec: never present a single attractive WLC figure)."""

    A1_A3 = "A1-A3"  # product stage
    A4 = "A4"        # transport to site
    A5 = "A5"        # construction/installation
    B1_B5 = "B1-B5"  # use stage, incl. replacement
    C1_C4 = "C1-C4"  # end of life
    D = "D"          # benefits/loads beyond system boundary


class DefensibilityLevel(str, Enum):
    """Replaces a single meaningless 'accuracy %' with a reproducibility-and-
    evidence based level. See spec section 11."""

    SCREENING = "screening"            # 60-75%
    DESIGN = "design"                  # 75-90%
    SPECIFICATION = "specification"    # 90-97%
    VERIFIED_ASSESSMENT = "verified"   # 97%+


class RecommendationDecision(str, Enum):
    DO = "do"
    TEST = "test"
    INVESTIGATE = "investigate"
    MONITOR = "monitor"


class FailureCategory(str, Enum):
    """Autopsy engine failure taxonomy (spec section 36)."""

    DATA = "data_failure"
    RETRIEVAL = "retrieval_failure"
    MAPPING = "mapping_failure"
    EPD = "epd_failure"
    UNIT = "unit_failure"
    CALCULATION = "calculation_failure"
    METHODOLOGY = "methodology_failure"
    HUMAN_REVIEW = "human_review_failure"
    RECOMMENDATION = "recommendation_failure"
    CLIENT_INPUT = "client_input_failure"


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.value:g} {self.unit}"


@dataclass
class DataField:
    """A single required input value, always carrying its provenance state.

    This is the atomic unit the materiality/request engine reasons about:
    every field on a MaterialInput that calculation depends on (quantity,
    grade, manufacturer, density, thickness, transport distance, ...) is
    represented as a DataField rather than a bare value.
    """

    name: str
    value: Optional[object] = None
    unit: Optional[str] = None
    state: DataState = DataState.MISSING_CRITICAL
    source: Optional[str] = None
    notes: Optional[str] = None

    @property
    def is_available(self) -> bool:
        return self.value is not None and self.state != DataState.MISSING_CRITICAL

    def verified(self, value, unit: Optional[str] = None, source: Optional[str] = None) -> "DataField":
        return DataField(self.name, value, unit or self.unit, DataState.VERIFIED, source, self.notes)


@dataclass
class MaterialInput:
    """One line item of client-supplied scope (typically one BoQ line after
    normalisation and material/element mapping)."""

    id: str
    name: str
    category: str  # e.g. "concrete", "steel", "insulation", "MEP"
    quantity: DataField  # DataField wrapping a Quantity-like value
    fields: dict[str, DataField] = field(default_factory=dict)
    epd_dataset_id: Optional[str] = None
    notes: list[str] = field(default_factory=list)

    def get(self, field_name: str) -> DataField:
        return self.fields.get(field_name, DataField(name=field_name))

    def set(self, data_field: DataField) -> None:
        self.fields[data_field.name] = data_field


@dataclass
class Project:
    """RICS requires these project-level declarations to be captured before
    any WLCA output is produced (location, GIA, phase, RSP, scope)."""

    id: str
    name: str
    location: DataField
    gia_m2: DataField
    phase: DataField  # e.g. RIBA stage / project phase
    reference_study_period_years: DataField
    scope: DataField  # declared modules in scope, e.g. "A1-A5, B, C, D"
    materials: list[MaterialInput] = field(default_factory=list)

    def project_level_fields(self) -> list[DataField]:
        return [
            self.location,
            self.gia_m2,
            self.phase,
            self.reference_study_period_years,
            self.scope,
        ]


@dataclass
class EPDRecord:
    """A single carbon factor dataset entry with full traceability metadata.

    Hard rule enforced elsewhere (epd_repository.select_factor): a factor can
    only be used by the calculation engine if it resolves to one of these
    records. No source, no factor -- ever.
    """

    dataset_id: str
    source: str                 # e.g. "EPD International", "ICE DB", "generic-regional"
    publisher: str
    manufacturer: Optional[str]
    product_name: str
    product_family: str
    country: str                # geographic scope of the data
    technology: str             # production technology/process represented
    declared_unit: str          # e.g. "kgCO2e/kg", "kgCO2e/m3", "kgCO2e/m2"
    factor_value: float
    reference_year: int
    publication_date: date
    valid_until: Optional[date]
    verification: str           # e.g. "third-party verified", "self-declared"
    epd_version: str
    lifecycle_modules: list[LifecycleModule]
    density_kg_per_m3: Optional[float] = None
    is_generic: bool = False    # True for regional/generic fallback datasets
    approved: bool = False      # human approval gate
    last_checked: Optional[date] = None
    notes: Optional[str] = None


@dataclass
class DataRequest:
    """One outbound question to the client, generated by the request engine."""

    material_id: str
    field_name: str
    priority: Priority
    question: str
    materiality_estimate_pct: float
    round_number: int
    rationale: str


@dataclass
class ModuleResult:
    module: LifecycleModule
    co2e_kg: float
    data_state: DataState
    epd_dataset_id: Optional[str]
    notes: list[str] = field(default_factory=list)


@dataclass
class MaterialResult:
    material_id: str
    material_name: str
    module_results: list[ModuleResult] = field(default_factory=list)

    @property
    def total_co2e_kg(self) -> float:
        return sum(r.co2e_kg for r in self.module_results)

    @property
    def worst_data_state(self) -> DataState:
        order = [DataState.MISSING_CRITICAL, DataState.PROXY, DataState.ESTIMATED, DataState.VERIFIED]
        states = {r.data_state for r in self.module_results} or {DataState.VERIFIED}
        for s in order:
            if s in states:
                return s
        return DataState.VERIFIED


@dataclass
class Assessment:
    """A single immutable calculation snapshot. New evidence produces a new
    Assessment version rather than mutating an old one (spec section 33/34)."""

    project_id: str
    version: int
    created_at: datetime
    material_results: list[MaterialResult]
    engine_version: str
    parent_version: Optional[int] = None
    change_reason: Optional[str] = None

    @property
    def total_co2e_kg(self) -> float:
        return sum(m.total_co2e_kg for m in self.material_results)

    @property
    def total_co2e_tonnes(self) -> float:
        return self.total_co2e_kg / 1000.0
