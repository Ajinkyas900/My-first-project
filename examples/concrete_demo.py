"""Reproduces the worked concrete example from the product spec (section 9):
5,000 m3 concrete, no EPD -> generic factor -> 1,250 tCO2e, low confidence ->
targeted data request -> client supplies grade + supplier + EPD -> recalculate
-> 1,010 tCO2e, a -240 tCO2e / -19.2% change, explained rather than silently
overwritten.

Run with: python3 -m examples.concrete_demo
"""
from __future__ import annotations

from wlca_engine.models import DataField, DataState, MaterialInput, Project
from wlca_engine.pipeline import run
from wlca_engine.reports import generate_all_reports
from wlca_engine.seed_data import build_seed_repository
from wlca_engine.versioning import AssessmentStore


def build_project() -> Project:
    verified = lambda name, value, unit=None: DataField(name, value, unit, DataState.VERIFIED, source="client")
    return Project(
        id="proj-001",
        name="Example Commercial Tower",
        location=verified("location", "India"),
        gia_m2=verified("gia_m2", 42000),
        phase=verified("phase", "RIBA Stage 3"),
        reference_study_period_years=verified("reference_study_period_years", 60),
        scope=verified("scope", "A1-A5, B4, C1-C4"),
        materials=[
            MaterialInput(
                id="mat-concrete-01",
                name="In-situ concrete, superstructure",
                category="concrete",
                quantity=verified("quantity", 5000, "m3"),
            ),
        ],
    )


def main() -> None:
    repo = build_seed_repository()
    store = AssessmentStore()
    project = build_project()

    print("=== Round 1: no EPD, no grade/manufacturer supplied ===")
    result_v1 = run(project, repo, store, change_reason="initial baseline")
    print(f"Total: {result_v1.assessment.total_co2e_tonnes:.0f} tCO2e")
    print(f"Defensibility: {result_v1.defensibility.level.value} ({result_v1.defensibility.score*100:.0f}%)")
    print()
    print("Data requests generated:")
    for req in result_v1.data_requests:
        print(f"  [round {req.round_number}] [{req.priority.value}] {req.question}")
    print()

    print("=== Client responds: grade C40/50, supplier 'Supplier X' ===")
    concrete = project.materials[0]
    concrete.set(DataField("grade", "C40/50", None, DataState.VERIFIED, source="client"))
    concrete.set(DataField("manufacturer_epd", "Supplier X", None, DataState.VERIFIED, source="client"))

    result_v2 = run(project, repo, store, change_reason="manufacturer EPD supplied for concrete (Supplier X, C40/50)")
    print(f"Total: {result_v2.assessment.total_co2e_tonnes:.0f} tCO2e")
    print(f"Defensibility: {result_v2.defensibility.level.value} ({result_v2.defensibility.score*100:.0f}%)")
    print()
    print(result_v2.change_summary.narrative())
    print()

    reports = generate_all_reports(project, result_v2)
    print("=== Executive Carbon Brief (v2) ===")
    print(reports["executive_brief"])


if __name__ == "__main__":
    main()
