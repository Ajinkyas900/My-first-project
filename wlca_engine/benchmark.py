"""Golden test set and release criteria gate (spec sections 39-40).

A golden case is a manually verified calculation: fixed inputs, a fixed
dataset, and an expected result someone checked by hand. Every engine or
dataset change is re-run against the whole library, and a release is blocked
unless the criteria in `RELEASE_CRITERIA` all hold.

The distinction that matters (spec section 11): this measures **calculation
reproducibility**, not physical accuracy. Passing at 99.9% means the engine
computes what it claims to compute, consistently -- not that the building's
real footprint is known to 0.1%.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .epd_repository import EPDRepository
from .models import LifecycleModule, Project
from .pipeline import run
from .project_io import load_project
from .seed_data import build_seed_repository
from .versioning import AssessmentStore

#: A result must match the verified figure to within this relative tolerance.
CALCULATION_TOLERANCE = 0.001  # 0.1% -> 99.9% reproducibility target


@dataclass
class GoldenCase:
    """One manually verified case."""

    id: str
    description: str
    project_path: str
    #: Expected values in tCO2e, keyed by module value ("A1-A3", "B6", ...).
    #: Only the modules listed are checked, so a case can pin the product
    #: stage without asserting every downstream default scenario.
    expected_modules_tco2e: dict[str, float]
    expected_total_tco2e: float | None = None
    expected_qa_pass: bool = True
    expected_blocked_modules: list[str] = field(default_factory=list)


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    max_relative_error: float = 0.0


@dataclass
class BenchmarkReport:
    results: list[CaseResult]

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return self.passed_count / self.total if self.total else 0.0

    @property
    def worst_relative_error(self) -> float:
        return max((r.max_relative_error for r in self.results), default=0.0)

    def summary(self) -> str:
        lines = [
            f"Golden test set: {self.passed_count}/{self.total} passed "
            f"({self.pass_rate*100:.2f}%), worst relative error "
            f"{self.worst_relative_error*100:.4f}%.",
        ]
        for r in self.results:
            if not r.passed:
                lines.append(f"  FAIL {r.case_id}")
                for failure in r.failures:
                    lines.append(f"       {failure}")
        return "\n".join(lines)


def run_case(case: GoldenCase, repo: EPDRepository | None = None) -> CaseResult:
    repo = repo or build_seed_repository()
    project: Project = load_project(case.project_path)
    result = run(project, repo, AssessmentStore(), change_reason=f"golden case {case.id}")

    failures: list[str] = []
    max_error = 0.0

    module_totals = {m.value: v / 1000 for m, v in result.assessment.module_totals_kg().items()}
    for module_name, expected in case.expected_modules_tco2e.items():
        actual = module_totals.get(module_name)
        if actual is None:
            failures.append(f"module {module_name} expected {expected:g} tCO2e but was not produced")
            continue
        error = _relative_error(actual, expected)
        max_error = max(max_error, error)
        if error > CALCULATION_TOLERANCE:
            failures.append(
                f"module {module_name}: expected {expected:,.4f} tCO2e, got {actual:,.4f} "
                f"({error*100:.4f}% off, tolerance {CALCULATION_TOLERANCE*100:g}%)"
            )

    if case.expected_total_tco2e is not None:
        actual_total = result.assessment.total_co2e_tonnes
        error = _relative_error(actual_total, case.expected_total_tco2e)
        max_error = max(max_error, error)
        if error > CALCULATION_TOLERANCE:
            failures.append(
                f"whole life total: expected {case.expected_total_tco2e:,.4f} tCO2e, "
                f"got {actual_total:,.4f} ({error*100:.4f}% off)"
            )

    if result.qa_report.passed != case.expected_qa_pass:
        failures.append(
            f"QA expected {'pass' if case.expected_qa_pass else 'fail'}, "
            f"got {'pass' if result.qa_report.passed else 'fail'}"
        )

    for expected_block in case.expected_blocked_modules:
        if not any(expected_block in b for b in result.defensibility.blocked_modules):
            failures.append(f"expected '{expected_block}' to be blocked, but it was not")

    return CaseResult(case.id, not failures, failures, max_error)


def _relative_error(actual: float, expected: float) -> float:
    if expected == 0:
        return 0.0 if actual == 0 else 1.0
    return abs(actual - expected) / abs(expected)


def run_benchmark(cases: list[GoldenCase], repo: EPDRepository | None = None) -> BenchmarkReport:
    return BenchmarkReport([run_case(case, repo) for case in cases])


def load_cases(path: str | Path) -> list[GoldenCase]:
    """Load a golden case library from JSON. Paths inside are resolved
    relative to the library file, so a case library is portable."""
    path = Path(path)
    raw = json.loads(path.read_text())
    cases = []
    for entry in raw:
        project_path = (path.parent / entry["project_path"]).resolve()
        cases.append(GoldenCase(
            id=entry["id"],
            description=entry.get("description", ""),
            project_path=str(project_path),
            expected_modules_tco2e=entry.get("expected_modules_tco2e", {}),
            expected_total_tco2e=entry.get("expected_total_tco2e"),
            expected_qa_pass=entry.get("expected_qa_pass", True),
            expected_blocked_modules=entry.get("expected_blocked_modules", []),
        ))
    return cases


# ------------------------------------------------------- release gating

@dataclass
class ReleaseDecision:
    approved: bool
    criteria: dict[str, bool]
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        verdict = "APPROVED FOR RELEASE" if self.approved else "RELEASE BLOCKED"
        lines = [verdict, ""]
        for name, ok in self.criteria.items():
            lines.append(f"  [{'PASS' if ok else 'FAIL'}] {name}")
        if self.notes:
            lines.append("")
            lines.extend(f"  {n}" for n in self.notes)
        return "\n".join(lines)


def evaluate_release(
    report: BenchmarkReport,
    previous_report: BenchmarkReport | None = None,
) -> ReleaseDecision:
    """Spec section 40. A release is blocked unless every criterion holds.

    'No critical regression' is checked against the previous run: a case that
    used to pass and now fails blocks the release even if the overall pass
    rate still looks acceptable.
    """
    notes: list[str] = []

    reproducibility_ok = report.worst_relative_error <= CALCULATION_TOLERANCE
    all_cases_ok = report.pass_rate >= 1.0

    regression_ok = True
    if previous_report is not None:
        previously_passing = {r.case_id for r in previous_report.results if r.passed}
        now_failing = {r.case_id for r in report.results if not r.passed}
        regressions = previously_passing & now_failing
        if regressions:
            regression_ok = False
            notes.append(f"Regressions (previously passing, now failing): {', '.join(sorted(regressions))}")

        new_cases = {r.case_id for r in report.results} - {r.case_id for r in previous_report.results}
        if new_cases:
            notes.append(f"New cases added since last release: {', '.join(sorted(new_cases))}")
    else:
        notes.append("No previous benchmark supplied -- regression check is inconclusive, "
                     "treated as pass for a first release only.")

    criteria = {
        f"Calculation reproducibility within {CALCULATION_TOLERANCE*100:g}%": reproducibility_ok,
        "All golden cases pass": all_cases_ok,
        "No critical regression against previous release": regression_ok,
        "QA and methodology checks behaved as expected": all(
            not any("QA expected" in f for f in r.failures) for r in report.results
        ),
    }

    if not all_cases_ok:
        failing = [r.case_id for r in report.results if not r.passed]
        notes.append(f"Failing cases: {', '.join(failing)}")

    return ReleaseDecision(approved=all(criteria.values()), criteria=criteria, notes=notes)
