"""Automated QA / reconciliation engine.

These are deterministic structural checks run over an Assessment before it
is allowed to reach confidence scoring or reporting -- they catch internal
inconsistencies (a missing-critical module reporting a non-zero value, a
module silently dropped, a negative total) rather than second-guessing the
carbon numbers themselves.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Assessment, DataState


@dataclass
class QAIssue:
    severity: str  # "error" | "warning"
    material_id: str
    message: str


@dataclass
class QAReport:
    issues: list[QAIssue]

    @property
    def passed(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)


def run_qa(assessment: Assessment) -> QAReport:
    issues: list[QAIssue] = []

    for mat in assessment.material_results:
        if not mat.module_results:
            issues.append(QAIssue("error", mat.material_id, "no module results at all -- material dropped"))
            continue

        seen_modules = set()
        for mr in mat.module_results:
            if mr.module in seen_modules:
                issues.append(QAIssue("error", mat.material_id, f"module {mr.module.value} reported more than once"))
            seen_modules.add(mr.module)

            if mr.co2e_kg < 0:
                issues.append(QAIssue("error", mat.material_id, f"{mr.module.value}: negative CO2e"))

            if mr.data_state == DataState.MISSING_CRITICAL and mr.co2e_kg != 0:
                issues.append(QAIssue(
                    "error", mat.material_id,
                    f"{mr.module.value}: flagged missing-critical but carries a non-zero value "
                    "-- a critical gap must never silently contribute to the total",
                ))

            if mr.data_state != DataState.VERIFIED and not mr.notes:
                issues.append(QAIssue(
                    "warning", mat.material_id,
                    f"{mr.module.value}: state is {mr.data_state.value} but has no disclosure notes",
                ))

    recomputed_total = sum(r.co2e_kg for m in assessment.material_results for r in m.module_results)
    if abs(recomputed_total - assessment.total_co2e_kg) > 1e-6:
        issues.append(QAIssue("error", "*", "assessment total does not reconcile with module-level sum"))

    return QAReport(issues)
