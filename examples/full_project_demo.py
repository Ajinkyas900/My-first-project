"""A small multi-material project demonstrating:
  - progressive, ranked data requests across several materials
  - a hard block on insulation A1-A3 because density/thickness are unknown
    (no defensible unit conversion -- spec Failures #2/#5)
  - hotspot + decarbonisation output
  - all four report views (technical / executive / action register / roadmap)

Run with: python3 -m examples.full_project_demo
"""
from __future__ import annotations

from wlca_engine.models import DataField, DataState, MaterialInput, Project
from wlca_engine.pipeline import run
from wlca_engine.reports import generate_all_reports
from wlca_engine.seed_data import build_seed_repository
from wlca_engine.versioning import AssessmentStore


def verified(name, value, unit=None):
    return DataField(name, value, unit, DataState.VERIFIED, source="client")


def build_project() -> Project:
    return Project(
        id="proj-002",
        name="Mixed-Use Development, Block B",
        location=verified("location", "India"),
        gia_m2=verified("gia_m2", 28000),
        phase=verified("phase", "RIBA Stage 3"),
        reference_study_period_years=verified("reference_study_period_years", 60),
        scope=verified("scope", "A1-A5, B4, C1-C4"),
        materials=[
            MaterialInput(
                id="mat-concrete", name="In-situ concrete, frame", category="concrete",
                quantity=verified("quantity", 3200, "m3"),
            ),
            MaterialInput(
                id="mat-steel", name="Reinforcement steel", category="steel",
                quantity=verified("quantity", 420, "kg"),
            ),
            MaterialInput(
                id="mat-insulation", name="Facade mineral wool insulation", category="insulation",
                quantity=verified("quantity", 6000, "m2"),
                # density and thickness deliberately withheld -- these fields
                # cannot be defaulted, so A1-A3 for this item will be blocked
                # rather than guessed.
            ),
        ],
    )


def main() -> None:
    repo = build_seed_repository()
    store = AssessmentStore()
    project = build_project()

    result = run(project, repo, store, change_reason="initial baseline", requests_per_round=3)

    print(f"Baseline total: {result.assessment.total_co2e_tonnes:.0f} tCO2e")
    print(f"Defensibility: {result.defensibility.level.value} ({result.defensibility.score*100:.0f}%)")
    print()
    print("QA:", "PASS" if result.qa_report.passed else "FAIL")
    for issue in result.qa_report.issues:
        print(f"  [{issue.severity}] {issue.material_id}: {issue.message}")
    print()

    print("Hotspots:")
    for h in result.hotspots:
        avoid = "avoidable" if h.avoidable else "not classified as avoidable"
        print(f"  {h.material_name}: {h.co2e_tonnes:.1f} tCO2e ({h.pct_of_total:.0f}%, {avoid})")
    print()

    print(f"Progressive data requests (round 1 of {max((r.round_number for r in result.data_requests), default=1)}):")
    for req in result.project_level_requests:
        print(f"  [round {req.round_number}] [{req.priority.value}] {req.question}")
    for req in [r for r in result.data_requests if r.round_number == 1]:
        print(f"  [round {req.round_number}] [{req.priority.value}] {req.question}")
    print()

    reports = generate_all_reports(project, result)
    for name, text in reports.items():
        print(f"----- {name} -----")
        print(text)
        print()


if __name__ == "__main__":
    main()
