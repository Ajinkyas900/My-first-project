"""A multi-material project exercising the full A-D engine, demonstrating:

  - all lifecycle modules A1-A3 through D, kept separate, with D outside the total
  - the MEP branch running through its own evidence hierarchy
  - a hard block on insulation A1-A3 because density/thickness are unknown
  - a blocked item still demanding the data that would unblock it
  - hotspots, cost-carbon trade-off, and all four report views
  - the autopsy classifying what the engine could not do well

Run with: python3 -m examples.full_project_demo
"""
from __future__ import annotations

from wlca_engine.autopsy import run_autopsy
from wlca_engine.models import MODULE_ORDER, DataField, DataState, MaterialInput, Project
from wlca_engine.pipeline import run
from wlca_engine.reports import generate_all_reports
from wlca_engine.seed_data import build_seed_repository
from wlca_engine.versioning import AssessmentStore


def verified(name, value, unit=None):
    return DataField(name, value, unit, DataState.VERIFIED, source="client")


def build_project() -> Project:
    project = Project(
        id="proj-002",
        name="Mixed-Use Development, Block B",
        location=verified("location", "India"),
        gia_m2=verified("gia_m2", 28000),
        phase=verified("phase", "RIBA Stage 3"),
        reference_study_period_years=verified("reference_study_period_years", 60),
        scope=verified("scope", "A1-A5, B1-B7, C1-C4, D"),
        materials=[
            MaterialInput(
                id="mat-concrete", name="In-situ concrete, frame", category="concrete",
                quantity=verified("quantity", 3200, "m3"),
            ),
            MaterialInput(
                id="mat-steel", name="Reinforcement steel", category="steel",
                quantity=verified("quantity", 420000, "kg"),
            ),
            MaterialInput(
                id="mat-insulation", name="Facade mineral wool insulation", category="insulation",
                quantity=verified("quantity", 6000, "m2"),
                # Density and thickness deliberately withheld: the EPD is
                # mass-declared, so A1-A3 is blocked rather than guessed.
            ),
            MaterialInput(
                id="mat-chillers", name="Chillers", category="mep",
                quantity=verified("quantity", 4, "item"),
            ),
        ],
    )
    project.annual_energy_kwh = verified("annual_energy_kwh", 2_100_000)
    project.grid_factor_kg_per_kwh = verified("grid_factor_kg_per_kwh", 0.71)
    project.grid_decarbonisation_pct_per_year = verified("grid_decarbonisation_pct_per_year", 0.03)
    return project


def main() -> None:
    repo = build_seed_repository()
    store = AssessmentStore()
    project = build_project()

    project.materials[3].set(verified("mep_subsystem", "chiller"))
    project.materials[3].set(verified("equipment_mass_kg", 1800))
    project.materials[3].set(verified("material_composition", "mixed"))
    project.materials[3].set(verified("refrigerant_type", "R32"))
    project.materials[3].set(verified("refrigerant_charge_kg", 45))

    result = run(project, repo, store, change_reason="initial baseline", requests_per_round=4)
    a = result.assessment

    print(f"Whole life carbon (A-C): {a.total_co2e_tonnes:,.0f} tCO2e")
    print(f"Module D (separate):     {a.module_d_co2e_kg/1000:+,.0f} tCO2e")
    print(f"Defensibility: {result.defensibility.level.value} "
          f"({result.defensibility.score*100:.0f}% evidence-backed)")
    print()

    print("By module:")
    totals = a.module_totals_kg()
    for module in MODULE_ORDER:
        if module in totals:
            print(f"  {module.value:>6}  {totals[module]/1000:>12,.1f} t")
    print()

    print("QA:", "PASS" if result.qa_report.passed else "FAIL")
    for issue in result.qa_report.issues:
        print(f"  [{issue.severity}] {issue.material_id}: {issue.message}")
    print()

    print("Hotspots:")
    for h in result.hotspots:
        avoid = "avoidable" if h.avoidable else "-"
        print(f"  {h.material_name[:44]:<46} {h.co2e_tonnes:>10,.0f} t "
              f"({h.pct_of_total:>5.1f}%, {avoid})")
    print()

    max_round = max((r.round_number for r in result.data_requests), default=1)
    print(f"Data requests -- round 1 of {max_round}:")
    for req in result.project_level_requests:
        print(f"  [{req.priority.value}] {req.question}")
    for req in [r for r in result.data_requests if r.round_number == 1]:
        print(f"  [{req.priority.value}] {req.question}")
    print()

    print("=" * 70)
    print("AUTOPSY -- what the engine could not do well")
    print("=" * 70)
    print(run_autopsy(result).summary())
    print()

    reports = generate_all_reports(project, result)
    for name, text in reports.items():
        print("=" * 70)
        print(name.upper())
        print("=" * 70)
        print(text)
        print()


if __name__ == "__main__":
    main()
