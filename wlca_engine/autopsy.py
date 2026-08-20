"""Autopsy engine (spec sections 36-38).

After every assessment, record what actually went wrong -- not to grade the
building, but to grade *the system*. Findings are classified into the ten
failure categories so that, across a portfolio, weak areas become visible
and measurable ("MEP mapping errors 17 -> 6") rather than anecdotal.

Two deliberate constraints, from spec section 38:

  * The autopsy produces evidence for a human to act on. It does not
    silently retrain or rewrite rules -- the loop is
    PROJECT -> ERROR -> ROOT CAUSE -> RULE CHANGE -> TEST -> BENCHMARK ->
    APPROVAL -> PRODUCTION, and only a human closes the last three steps.
  * Findings are derived from the assessment record, not from a model's
    opinion about the assessment.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .mep import MEPEvidenceTier
from .models import Assessment, DataState, FailureCategory, LifecycleModule
from .pipeline import PipelineResult


@dataclass
class Finding:
    category: FailureCategory
    material_id: str
    detail: str
    #: True where the assessment could not proceed at all for this item,
    #: as opposed to proceeding on weaker evidence.
    blocking: bool = False


@dataclass
class AutopsyReport:
    project_id: str
    assessment_version: int
    findings: list[Finding] = field(default_factory=list)

    def by_category(self) -> dict[FailureCategory, int]:
        return dict(Counter(f.category for f in self.findings))

    @property
    def blocking_count(self) -> int:
        return sum(1 for f in self.findings if f.blocking)

    def summary(self) -> str:
        if not self.findings:
            return (f"Autopsy v{self.assessment_version}: no failures recorded -- "
                    "every item resolved to approved, representative evidence.")
        counts = self.by_category()
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        lines = [
            f"Autopsy v{self.assessment_version}: {len(self.findings)} finding(s), "
            f"{self.blocking_count} blocking.",
        ]
        for category, count in ranked:
            lines.append(f"  {category.value}: {count}")
        return "\n".join(lines)


def run_autopsy(result: PipelineResult) -> AutopsyReport:
    """Classify what the engine could not do well on this assessment."""
    assessment: Assessment = result.assessment
    report = AutopsyReport(assessment.project_id, assessment.version)

    for material in assessment.material_results:
        for module in material.module_results:
            note = "; ".join(module.notes)

            if module.data_state is DataState.MISSING_CRITICAL:
                category = _classify_blocked(module.module, note)
                report.findings.append(Finding(
                    category, material.material_id,
                    f"{module.module.value} not calculated: {note}", blocking=True,
                ))
            elif module.data_state is DataState.PROXY:
                report.findings.append(Finding(
                    _classify_proxy(module.module, note), material.material_id,
                    f"{module.module.value} relied on a proxy: {note}",
                ))

    # An EPD search that returned nothing, or nothing approvable, is a
    # retrieval/EPD failure distinct from the client failing to send data.
    for material_id, selection in result.epd_selections.items():
        if selection.selected is None:
            report.findings.append(Finding(
                FailureCategory.RETRIEVAL, material_id,
                f"no usable dataset returned: {selection.rationale}", blocking=True,
            ))
        elif selection.needs_human_approval:
            report.findings.append(Finding(
                FailureCategory.EPD, material_id,
                f"dataset required human approval: {selection.rationale}",
            ))

    # MEP sitting on the lowest evidence tier is a known weak spot worth
    # tracking separately (spec section 37's worked example).
    for material_id, evidence in result.mep_evidence.items():
        if evidence.tier is MEPEvidenceTier.MASS_PROXY:
            report.findings.append(Finding(
                FailureCategory.DATA, material_id,
                "MEP item resolved only to a category mass proxy -- no EPD, no TM65 data",
            ))
        elif evidence.tier is MEPEvidenceTier.NONE:
            report.findings.append(Finding(
                FailureCategory.CLIENT_INPUT, material_id,
                "MEP item had no equipment mass, so no evidence tier was reachable",
                blocking=True,
            ))

    for issue in result.qa_report.issues:
        if issue.severity == "error":
            report.findings.append(Finding(
                FailureCategory.CALCULATION, issue.material_id, issue.message, blocking=True,
            ))

    return report


def _classify_blocked(module: LifecycleModule, note: str) -> FailureCategory:
    lowered = note.lower()
    if "cannot convert" in lowered or "mass basis unavailable" in lowered:
        return FailureCategory.UNIT
    if "quantity" in lowered:
        return FailureCategory.CLIENT_INPUT
    if "no dataset" in lowered or "no gwp value" in lowered or "no source" in lowered:
        return FailureCategory.RETRIEVAL
    if "energy model" in lowered or "grid carbon factor" in lowered:
        return FailureCategory.CLIENT_INPUT
    if "not approved" in lowered or "representativeness" in lowered:
        return FailureCategory.EPD
    return FailureCategory.DATA


def _classify_proxy(module: LifecycleModule, note: str) -> FailureCategory:
    lowered = note.lower()
    if "default scenario" in lowered:
        return FailureCategory.METHODOLOGY
    if "generic" in lowered or "pending human approval" in lowered:
        return FailureCategory.EPD
    return FailureCategory.DATA


# ------------------------------------------------- portfolio aggregation

@dataclass
class PortfolioAutopsy:
    """Spec section 37: aggregate across projects so weak areas become
    measurable rather than anecdotal."""

    reports: list[AutopsyReport] = field(default_factory=list)

    def add(self, report: AutopsyReport) -> None:
        self.reports.append(report)

    def category_counts(self) -> dict[FailureCategory, int]:
        counter: Counter = Counter()
        for report in self.reports:
            counter.update(f.category for f in report.findings)
        return dict(counter)

    def weakest_areas(self, top_n: int = 3) -> list[tuple[FailureCategory, int]]:
        return sorted(self.category_counts().items(), key=lambda kv: kv[1], reverse=True)[:top_n]

    def improvement_brief(self) -> str:
        """What a human should change next, ranked by observed frequency."""
        if not self.reports:
            return "No assessments recorded yet."
        counts = self.category_counts()
        total = sum(counts.values())
        if total == 0:
            return f"{len(self.reports)} assessment(s) recorded, no failures observed."

        lines = [
            f"Across {len(self.reports)} assessment(s): {total} finding(s).",
            "",
            "Ranked weak areas -- each needs a rule, dataset or prompt change, "
            "validated against the golden test set before release:",
        ]
        for category, count in self.weakest_areas(top_n=5):
            lines.append(f"  {category.value:<26} {count:>4}  ({count/total*100:.0f}% of findings)"
                         f"   -> {_REMEDY[category]}")
        return "\n".join(lines)


_REMEDY: dict[FailureCategory, str] = {
    FailureCategory.DATA: "expand the dataset library for these categories",
    FailureCategory.RETRIEVAL: "improve EPD search coverage and indexing",
    FailureCategory.MAPPING: "add mapping rules for the mis-mapped descriptions",
    FailureCategory.EPD: "widen the approved-dataset pool for this geography",
    FailureCategory.UNIT: "capture density/thickness earlier in the data request round",
    FailureCategory.CALCULATION: "fix the engine defect and add a regression case",
    FailureCategory.METHODOLOGY: "replace default scenarios with project-specific ones",
    FailureCategory.HUMAN_REVIEW: "review approval turnaround and reviewer capacity",
    FailureCategory.RECOMMENDATION: "revisit the intervention library and feasibility gates",
    FailureCategory.CLIENT_INPUT: "move these fields earlier in the client data request",
}
