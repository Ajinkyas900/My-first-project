"""Four report views generated from one engine run (spec section 32):
Technical WLCA (assessor), Executive Carbon Brief (director/client),
Action Register (PM/project team), Decarbonisation Roadmap (sustainability
leadership). One PipelineResult, four audiences.
"""
from __future__ import annotations

from .confidence import honesty_layer
from .models import Project, RecommendationDecision
from .pipeline import PipelineResult


def technical_wlca_report(project: Project, result: PipelineResult) -> str:
    lines = [f"# Technical WLCA -- {project.name}", "", f"Assessment v{result.assessment.version} "
             f"({result.assessment.change_reason}), engine {result.assessment.engine_version}", ""]
    lines.append(f"**Total: {result.assessment.total_co2e_tonnes:.1f} tCO2e** "
                 f"(defensibility: {result.defensibility.level.value}, "
                 f"{result.defensibility.score*100:.0f}%)")
    lines.append("")
    lines.append("| Material | Module | tCO2e | State | EPD / Source | Notes |")
    lines.append("|---|---|---|---|---|---|")
    for m in result.assessment.material_results:
        for r in m.module_results:
            lines.append(
                f"| {m.material_name} | {r.module.value} | {r.co2e_kg/1000:.2f} | {r.data_state.value} | "
                f"{r.epd_dataset_id or '-'} | {'; '.join(r.notes) or '-'} |"
            )
    lines.append("")
    lines.append("## QA")
    if result.qa_report.passed:
        lines.append("PASS -- no blocking QA errors.")
    else:
        lines.append("FAILURES:")
        for issue in result.qa_report.issues:
            if issue.severity == "error":
                lines.append(f"- [{issue.material_id}] {issue.message}")
    warnings = [i for i in result.qa_report.issues if i.severity == "warning"]
    if warnings:
        lines.append("")
        lines.append("Warnings:")
        for issue in warnings:
            lines.append(f"- [{issue.material_id}] {issue.message}")
    lines.append("")
    lines.append("## Honesty layer")
    lines.append(honesty_layer(result.defensibility))
    if result.change_summary:
        lines.append("")
        lines.append("## Version change")
        lines.append(result.change_summary.narrative())
    return "\n".join(lines)


def executive_carbon_brief(project: Project, result: PipelineResult) -> str:
    lines = [f"# Project Carbon Decision -- {project.name}", ""]
    lines.append(f"Baseline WLCA: {result.assessment.total_co2e_tonnes:,.0f} tCO2e")
    lines.append(f"Confidence: {result.defensibility.score*100:.0f}% ({result.defensibility.level.value})")
    if result.hotspots:
        top = result.hotspots[0]
        lines.append(f"Largest hotspot: {top.material_name} -- {top.pct_of_total:.0f}%")
    avoidable = [h for h in result.hotspots if h.avoidable]
    if avoidable:
        top_avoid = avoidable[0]
        lines.append(f"Largest avoidable hotspot: {top_avoid.material_name} -- {top_avoid.pct_of_total:.0f}%")
    lines.append("")
    lines.append("## Top actions")
    lines.append("| Action | Reduction (tCO2e) | Cost impact | Confidence | Decision |")
    lines.append("|---|---|---|---|---|")
    total_reduction = 0.0
    for rec in [r for r in result.recommendations if r.excluded_reason is None][:5]:
        total_reduction += rec.carbon_saving_tco2e
        cost = f"{rec.cost_delta_pct:+.0%}"
        conf = "High" if rec.impact_score >= 0.5 else "Medium" if rec.impact_score >= 0.25 else "Low"
        lines.append(
            f"| {rec.intervention.name} | {rec.carbon_saving_tco2e:.0f} | {cost} | {conf} | "
            f"{rec.decision.value.upper()} |"
        )
    if result.assessment.total_co2e_tonnes:
        pct = total_reduction / result.assessment.total_co2e_tonnes * 100
        lines.append("")
        lines.append(f"Potential reduction identified: {total_reduction:,.0f} tCO2e / {pct:.1f}%")
    do_now = [r for r in result.recommendations if r.decision == RecommendationDecision.DO]
    if do_now:
        names = ", ".join(r.intervention.name for r in do_now[:3])
        lines.append(f"{len(do_now)} action(s) should be incorporated before detailed design freeze: {names}.")
    return "\n".join(lines)


def action_register(project: Project, result: PipelineResult) -> str:
    lines = [f"# Action Register -- {project.name}", ""]
    lines.append("| Material | Field needed | Priority | Round | Question | Responsible |")
    lines.append("|---|---|---|---|---|---|")
    for req in result.project_level_requests + result.data_requests:
        responsible = "Client / Design lead" if req.material_id == "*project*" else "Design team / Procurement"
        lines.append(
            f"| {req.material_id} | {req.field_name} | {req.priority.value} | {req.round_number} | "
            f"{req.question} | {responsible} |"
        )
    lines.append("")
    lines.append("## Decarbonisation actions to specify")
    lines.append("| Material | Intervention | Spec change | Owner | Decision |")
    lines.append("|---|---|---|---|---|")
    for rec in [r for r in result.recommendations if r.excluded_reason is None]:
        lines.append(
            f"| {rec.hotspot.material_name} | {rec.intervention.name} | {rec.intervention.description} | "
            f"Design team | {rec.decision.value.upper()} |"
        )
    return "\n".join(lines)


_PATHWAY_STAGES = ["avoid", "reduce", "optimise", "electrify", "renewable", "circularity"]

_STAGE_KEYWORDS = {
    "avoid": ("alt-structure", "material-reuse"),
    "reduce": ("reduce-cement", "recycled-steel"),
    "optimise": ("low-carbon-mix", "mep-optimisation", "facade-optimisation"),
    "circularity": ("material-reuse",),
}


def decarbonisation_roadmap(project: Project, result: PipelineResult) -> str:
    lines = [f"# Decarbonisation Roadmap -- {project.name}", ""]
    lines.append(f"Baseline: {result.assessment.total_co2e_tonnes:,.0f} tCO2e")
    lines.append("")
    lines.append("Reduction is prioritised before compensation: Avoid -> Reduce -> Optimise -> "
                 "Electrify -> Renewable -> Circularity -> Residual carbon -> Validated mitigation/removal.")
    lines.append("")
    accepted = [r for r in result.recommendations if r.excluded_reason is None]
    assigned_ids: set[str] = set()
    for stage in _PATHWAY_STAGES:
        keywords = _STAGE_KEYWORDS.get(stage, ())
        stage_recs = [r for r in accepted if r.intervention.id in keywords and r.intervention.id not in assigned_ids]
        assigned_ids.update(r.intervention.id for r in stage_recs)
        lines.append(f"## {stage.title()}")
        if stage_recs:
            for r in stage_recs:
                lines.append(f"- {r.intervention.name} ({r.hotspot.material_name}): "
                              f"-{r.carbon_saving_tco2e:.0f} tCO2e, {r.decision.value.upper()}")
        else:
            lines.append("- No qualifying interventions identified at this pathway stage yet.")
    remaining = [r for r in accepted if r.intervention.id not in assigned_ids]
    if remaining:
        lines.append("## Other identified interventions")
        for r in remaining:
            lines.append(f"- {r.intervention.name} ({r.hotspot.material_name}): "
                          f"-{r.carbon_saving_tco2e:.0f} tCO2e, {r.decision.value.upper()}")
    total_saving = sum(r.carbon_saving_tco2e for r in accepted)
    residual = max(0.0, result.assessment.total_co2e_tonnes - total_saving)
    lines.append("")
    lines.append(f"## Residual carbon (post identified interventions): {residual:,.0f} tCO2e")
    lines.append("Residual carbon should be addressed via validated mitigation/removal only after "
                 "avoid/reduce/optimise/electrify/renewable/circularity options are exhausted.")
    return "\n".join(lines)


def generate_all_reports(project: Project, result: PipelineResult) -> dict[str, str]:
    return {
        "technical_wlca": technical_wlca_report(project, result),
        "executive_brief": executive_carbon_brief(project, result),
        "action_register": action_register(project, result),
        "decarbonisation_roadmap": decarbonisation_roadmap(project, result),
    }
