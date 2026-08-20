"""Four report views generated from one engine run (spec section 32):
Technical WLCA (assessor), Executive Carbon Brief (director/client),
Action Register (PM/project team), Decarbonisation Roadmap (sustainability
leadership). One PipelineResult, four audiences.

A/B/C/D are always presented as separate stages, and module D is always
shown outside the headline figure (spec section 21).
"""
from __future__ import annotations

from .confidence import honesty_layer
from .cost import cost_carbon_curve, curve_narrative
from .models import MODULE_ORDER, LifecycleModule, Project, RecommendationDecision
from .pipeline import PipelineResult

_STAGE_LABELS = {
    "A": "A -- Product & construction",
    "B": "B -- Use stage",
    "C": "C -- End of life",
    "D": "D -- Beyond system boundary",
}


def _stage_table(result: PipelineResult) -> list[str]:
    a = result.assessment
    stages = a.stage_totals_kg()
    total = a.total_co2e_kg or 1.0
    lines = ["| Stage | tCO2e | % of A-C |", "|---|---:|---:|"]
    for key in ("A", "B", "C"):
        if key in stages:
            lines.append(f"| {_STAGE_LABELS[key]} | {stages[key]/1000:,.1f} | "
                         f"{stages[key]/total*100:.1f}% |")
    lines.append(f"| **Whole life (A-C)** | **{a.total_co2e_tonnes:,.1f}** | **100%** |")
    if "D" in stages:
        lines.append(f"| {_STAGE_LABELS['D']} | {stages['D']/1000:,.1f} | *reported separately* |")
    return lines


def technical_wlca_report(project: Project, result: PipelineResult) -> str:
    a = result.assessment
    lines = [
        f"# Technical WLCA -- {project.name}",
        "",
        f"Assessment v{a.version} ({a.change_reason}), engine {a.engine_version}, "
        f"generated {a.created_at:%Y-%m-%d %H:%M} UTC",
        "",
        "## Declared basis",
        "",
        "| Declaration | Value |",
        "|---|---|",
    ]
    for f in project.project_level_fields():
        value = f.value if f.is_available else "**NOT DECLARED**"
        lines.append(f"| {f.name.replace('_', ' ').title()} | {value} |")
    lines.append("")

    lines.append("## Result by stage")
    lines.append("")
    lines.extend(_stage_table(result))
    lines.append("")
    lines.append("Module D is a benefit beyond the system boundary and is never netted "
                 "off the whole life figure.")
    lines.append("")

    lines.append("## Result by module")
    lines.append("")
    lines.append("| Module | tCO2e |")
    lines.append("|---|---:|")
    totals = a.module_totals_kg()
    for module in MODULE_ORDER:
        if module in totals:
            lines.append(f"| {module.value} | {totals[module]/1000:,.2f} |")
    lines.append("")

    lines.append("## Line-by-line audit trail")
    lines.append("")
    lines.append("| Material | Module | tCO2e | State | EPD / Source | Basis & assumptions |")
    lines.append("|---|---|---:|---|---|---|")
    for m in a.material_results:
        for r in m.module_results:
            notes = "; ".join(r.notes).replace("|", "\\|") or "-"
            lines.append(
                f"| {m.material_name} | {r.module.value} | {r.co2e_kg/1000:,.3f} | "
                f"{r.data_state.value} | {r.epd_dataset_id or '-'} | {notes} |"
            )
    lines.append("")

    if result.mep_evidence:
        lines.append("## MEP evidence tiers")
        lines.append("")
        lines.append("| Item | Evidence tier | Basis |")
        lines.append("|---|---|---|")
        name_by_id = {m.id: m.name for m in project.materials}
        for material_id, evidence in result.mep_evidence.items():
            lines.append(f"| {name_by_id.get(material_id, material_id)} | "
                         f"{evidence.tier.value} | {evidence.rationale} |")
        lines.append("")

    lines.append("## QA")
    lines.append("")
    if result.qa_report.passed:
        lines.append("PASS -- no blocking QA errors.")
    else:
        lines.append("**FAILURES:**")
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
    lines.append("")
    lines.append(honesty_layer(result.defensibility))

    if result.change_summary:
        lines.append("")
        lines.append("## Version change")
        lines.append("")
        lines.append(result.change_summary.narrative())
        lines.append("")
        lines.append("| Material | Delta tCO2e |")
        lines.append("|---|---:|")
        for mid, delta in sorted(result.change_summary.material_deltas.items(),
                                 key=lambda kv: abs(kv[1]), reverse=True):
            if abs(delta) > 0.001:
                lines.append(f"| {mid} | {delta:+,.2f} |")
    return "\n".join(lines)


def executive_carbon_brief(project: Project, result: PipelineResult) -> str:
    a = result.assessment
    lines = [f"# Project Carbon Decision -- {project.name}", ""]
    lines.append(f"**Baseline whole life carbon (A-C): {a.total_co2e_tonnes:,.0f} tCO2e**")
    gia = project.gia_m2
    if gia.is_available and gia.value:
        lines.append(f"Intensity: {a.total_co2e_kg/float(gia.value):,.0f} kgCO2e/m2 GIA")
    lines.append(f"Confidence: {result.defensibility.score*100:.0f}% evidence-backed "
                 f"({result.defensibility.level.value})")
    lines.append("")
    lines.extend(_stage_table(result))
    lines.append("")

    if result.hotspots:
        top = result.hotspots[0]
        lines.append(f"Largest hotspot: **{top.material_name}** -- {top.pct_of_total:.0f}%")
    avoidable = [h for h in result.hotspots if h.avoidable]
    if avoidable:
        lines.append(f"Largest avoidable hotspot: **{avoidable[0].material_name}** "
                     f"-- {avoidable[0].pct_of_total:.0f}%")
    lines.append("")

    lines.append("## Top actions")
    lines.append("")
    lines.append("| Action | Reduction (tCO2e) | Cost impact | Confidence | Decision |")
    lines.append("|---|---:|---|---|---|")
    accepted = [r for r in result.recommendations if r.excluded_reason is None]
    total_reduction = 0.0
    for rec in accepted[:5]:
        total_reduction += rec.carbon_saving_tco2e
        conf = "High" if rec.impact_score >= 0.5 else "Medium" if rec.impact_score >= 0.25 else "Low"
        lines.append(
            f"| {rec.intervention.name} | {rec.carbon_saving_tco2e:,.0f} | "
            f"{rec.cost_delta_pct:+.0%} | {conf} | **{rec.decision.value.upper()}** |"
        )
    if a.total_co2e_tonnes:
        pct = total_reduction / a.total_co2e_tonnes * 100
        lines.append("")
        lines.append(f"Potential reduction identified: **{total_reduction:,.0f} tCO2e "
                     f"({pct:.1f}% of whole life carbon)**")

    curve = cost_carbon_curve(accepted, project.currency)
    if curve:
        lines.append("")
        lines.append("## Cost / carbon trade-off")
        lines.append("")
        lines.append(f"| Option | Reduction (tCO2e) | Cost impact | {project.currency} per tCO2e saved |")
        lines.append("|---|---:|---|---:|")
        for point in curve:
            cost_per_t = ("--" if point.cost_per_tonne is None
                          else f"{point.cost_per_tonne:,.0f}")
            lines.append(f"| {point.name} | {point.carbon_saving_tco2e:,.0f} | "
                         f"{point.cost_delta_pct:+.0%} | {cost_per_t} |")
        narrative = curve_narrative(curve)
        if narrative:
            lines.append("")
            lines.append(narrative)

    do_now = [r for r in accepted if r.decision == RecommendationDecision.DO]
    if do_now:
        names = ", ".join(r.intervention.name for r in do_now[:3])
        lines.append("")
        lines.append(f"**{len(do_now)} action(s) should be incorporated before detailed "
                     f"design freeze:** {names}.")

    lines.append("")
    lines.append("## What we know and what we don't")
    lines.append("")
    lines.append(honesty_layer(result.defensibility))
    return "\n".join(lines)


def action_register(project: Project, result: PipelineResult) -> str:
    lines = [f"# Action Register -- {project.name}", ""]
    lines.append("## Outstanding data requests")
    lines.append("")
    lines.append("| Round | Priority | Material | Field needed | Effect | Responsible | Question |")
    lines.append("|---|---|---|---|---:|---|---|")
    for req in result.project_level_requests + result.data_requests:
        responsible = ("Client / Design lead" if req.material_id.startswith("*")
                       else "Design team / Procurement")
        question = req.question.replace("|", "\\|")
        lines.append(
            f"| {req.round_number} | {req.priority.value} | {req.material_id} | "
            f"{req.field_name} | {req.materiality_estimate_pct:.1f}% | {responsible} | {question} |"
        )
    lines.append("")
    lines.append("## Decarbonisation actions to specify")
    lines.append("")
    lines.append("| Material | Intervention | Specification change | Owner | Decision |")
    lines.append("|---|---|---|---|---|")
    for rec in [r for r in result.recommendations if r.excluded_reason is None]:
        lines.append(
            f"| {rec.hotspot.material_name} | {rec.intervention.name} | "
            f"{rec.intervention.description} | Design team | **{rec.decision.value.upper()}** |"
        )

    excluded = [r for r in result.recommendations if r.excluded_reason is not None]
    if excluded:
        lines.append("")
        lines.append("## Interventions considered and rejected")
        lines.append("")
        lines.append("| Intervention | Why not recommended |")
        lines.append("|---|---|")
        for rec in excluded:
            lines.append(f"| {rec.intervention.name} | {rec.excluded_reason} |")
    return "\n".join(lines)


_PATHWAY_STAGES = ["avoid", "reduce", "optimise", "electrify", "renewable", "circularity"]

_STAGE_KEYWORDS = {
    "avoid": ("alt-structure",),
    "reduce": ("reduce-cement", "recycled-steel"),
    "optimise": ("low-carbon-mix", "mep-optimisation", "facade-optimisation"),
    "circularity": ("material-reuse",),
}


def decarbonisation_roadmap(project: Project, result: PipelineResult) -> str:
    a = result.assessment
    lines = [f"# Decarbonisation Roadmap -- {project.name}", ""]
    lines.append(f"Baseline whole life carbon (A-C): **{a.total_co2e_tonnes:,.0f} tCO2e**")
    lines.append("")
    lines.append("Reduction is prioritised before compensation: "
                 "Avoid -> Reduce -> Optimise -> Electrify -> Renewable -> Circularity "
                 "-> Residual carbon -> Validated mitigation/removal.")
    lines.append("")

    accepted = [r for r in result.recommendations if r.excluded_reason is None]
    assigned: set[str] = set()
    for stage in _PATHWAY_STAGES:
        keywords = _STAGE_KEYWORDS.get(stage, ())
        stage_recs = [r for r in accepted
                      if r.intervention.id in keywords and r.intervention.id not in assigned]
        assigned.update(r.intervention.id for r in stage_recs)
        lines.append(f"## {stage.title()}")
        if stage_recs:
            for r in stage_recs:
                lines.append(f"- **{r.intervention.name}** ({r.hotspot.material_name}): "
                             f"-{r.carbon_saving_tco2e:,.0f} tCO2e, "
                             f"{r.decision.value.upper()}")
        else:
            lines.append("- No qualifying interventions identified at this pathway stage yet.")
        lines.append("")

    remaining = [r for r in accepted if r.intervention.id not in assigned]
    if remaining:
        lines.append("## Other identified interventions")
        for r in remaining:
            lines.append(f"- **{r.intervention.name}** ({r.hotspot.material_name}): "
                         f"-{r.carbon_saving_tco2e:,.0f} tCO2e, {r.decision.value.upper()}")
        lines.append("")

    total_saving = sum(r.carbon_saving_tco2e for r in accepted)
    residual = max(0.0, a.total_co2e_tonnes - total_saving)
    lines.append(f"## Residual carbon after identified interventions: "
                 f"{residual:,.0f} tCO2e")
    lines.append("")
    lines.append("Residual carbon should be addressed via validated mitigation or removal "
                 "only once the avoid / reduce / optimise / electrify / renewable / "
                 "circularity options above are exhausted.")

    operational = a.module_totals_kg().get(LifecycleModule.B6, 0.0)
    if operational and a.total_co2e_kg:
        share = operational / a.total_co2e_kg * 100
        if share > 40:
            lines.append("")
            lines.append(f"**Note:** operational energy (B6) is {share:.0f}% of whole life carbon. "
                         "The electrify and renewable stages of this pathway will therefore "
                         "dominate the outcome, and a grid decarbonisation trajectory should be "
                         "agreed with the client before targets are set.")
    return "\n".join(lines)


def generate_all_reports(project: Project, result: PipelineResult) -> dict[str, str]:
    return {
        "technical_wlca": technical_wlca_report(project, result),
        "executive_brief": executive_carbon_brief(project, result),
        "action_register": action_register(project, result),
        "decarbonisation_roadmap": decarbonisation_roadmap(project, result),
    }
