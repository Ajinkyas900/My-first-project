"""Command line interface -- the way an assessor actually runs the engine.

    python3 -m wlca_engine template  project.json      # write a blank project file
    python3 -m wlca_engine validate  project.json      # check the file parses
    python3 -m wlca_engine assess    project.json      # run and write reports
    python3 -m wlca_engine answer    project.json answers.json   # apply a round, recalculate

State between rounds lives in `<outdir>/assessment_history.json`, so
`answer` can diff the new version against the previous one and tell you why
the number moved.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .models import MODULE_ORDER, Assessment, MaterialResult, ModuleResult
from .models import DataState, LifecycleModule
from .confidence import honesty_layer
from .pipeline import run
from .project_io import (
    BLANK_PROJECT_TEMPLATE,
    ProjectFileError,
    apply_answers,
    dump_json,
    load_project,
    requests_to_dict,
    results_to_dict,
)
from .reports import generate_all_reports
from .seed_data import build_seed_repository
from .versioning import AssessmentStore

HISTORY_FILE = "assessment_history.json"


# ------------------------------------------------------------- history

def _save_history(store: AssessmentStore, project_id: str, outdir: Path) -> None:
    history = [
        {
            "version": a.version,
            "parent_version": a.parent_version,
            "created_at": a.created_at.isoformat(),
            "engine_version": a.engine_version,
            "change_reason": a.change_reason,
            "total_a_to_c_tco2e": round(a.total_co2e_tonnes, 3),
            "module_d_tco2e": round(a.module_d_co2e_kg / 1000, 3),
            "materials": [
                {
                    "material_id": m.material_id,
                    "material_name": m.material_name,
                    "modules": [
                        {
                            "module": r.module.value,
                            "co2e_kg": r.co2e_kg,
                            "data_state": r.data_state.value,
                            "epd_dataset_id": r.epd_dataset_id,
                            "notes": r.notes,
                        }
                        for r in m.module_results
                    ],
                }
                for m in a.material_results
            ],
        }
        for a in store.history(project_id)
    ]
    dump_json(history, outdir / HISTORY_FILE)


def _load_history(project_id: str, outdir: Path) -> AssessmentStore:
    """Rehydrate prior versions so a new run is recorded as the next version
    and can be diffed against the last one."""
    store = AssessmentStore()
    path = outdir / HISTORY_FILE
    if not path.exists():
        return store
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError:
        print(f"warning: {path} is corrupt; starting a fresh version history", file=sys.stderr)
        return store

    for entry in raw:
        materials = [
            MaterialResult(
                m["material_id"], m["material_name"],
                [
                    ModuleResult(
                        LifecycleModule(r["module"]), r["co2e_kg"],
                        DataState(r["data_state"]), r.get("epd_dataset_id"),
                        list(r.get("notes", [])),
                    )
                    for r in m["modules"]
                ],
            )
            for m in entry["materials"]
        ]
        store.add(Assessment(
            project_id=project_id,
            version=entry["version"],
            created_at=datetime.fromisoformat(entry["created_at"]),
            material_results=materials,
            engine_version=entry["engine_version"],
            parent_version=entry.get("parent_version"),
            change_reason=entry.get("change_reason"),
        ))
    return store


# ------------------------------------------------------------- printing

def _print_summary(project, result) -> None:
    a = result.assessment
    print()
    print("=" * 68)
    print(f"  {project.name}  --  assessment v{a.version}")
    print("=" * 68)
    print(f"  Whole life carbon (A-C): {a.total_co2e_tonnes:>14,.0f} tCO2e")
    d = a.module_d_co2e_kg / 1000
    if d:
        print(f"  Module D (reported separately, NOT netted off): {d:>+10,.0f} tCO2e")
    gia = project.gia_m2
    if gia.is_available and gia.value:
        print(f"  Intensity:               {a.total_co2e_kg / float(gia.value):>14,.0f} kgCO2e/m2 GIA")
    print()

    print("  By module:")
    totals = a.module_totals_kg()
    grand = a.total_co2e_kg or 1.0
    for module in MODULE_ORDER:
        if module not in totals:
            continue
        value = totals[module]
        share = "" if module is LifecycleModule.D else f"{value / grand * 100:>5.1f}%"
        print(f"    {module.value:>6}  {value/1000:>12,.1f} t  {share}")
    print()

    print(f"  Defensibility: {result.defensibility.level.value} "
          f"({result.defensibility.score*100:.0f}% evidence-backed)")
    print(f"  QA: {'PASS' if result.qa_report.passed else 'FAIL'}")
    for issue in result.qa_report.issues:
        if issue.severity == "error":
            print(f"    ERROR [{issue.material_id}] {issue.message}")
    print()

    if result.hotspots:
        print("  Top hotspots:")
        for h in result.hotspots[:5]:
            flag = "avoidable" if h.avoidable else "-"
            print(f"    {h.material_name[:40]:<42} {h.co2e_tonnes:>10,.0f} t  "
                  f"{h.pct_of_total:>5.1f}%  {flag}")
        print()

    round_1 = [r for r in result.project_level_requests + result.data_requests
               if r.round_number == 1]
    if round_1:
        total_requests = len(result.project_level_requests) + len(result.data_requests)
        print(f"  DATA REQUESTS -- round 1 of "
              f"{max(r.round_number for r in result.project_level_requests + result.data_requests)} "
              f"({len(round_1)} of {total_requests} total):")
        for r in round_1:
            print(f"    [{r.priority.value}] {r.material_id} / {r.field_name}")
            print(f"        {r.question}")
        print()


# ------------------------------------------------------------- commands

def cmd_template(args) -> int:
    path = Path(args.project)
    if path.exists() and not args.force:
        print(f"error: {path} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    dump_json(BLANK_PROJECT_TEMPLATE, path)
    print(f"Wrote blank project template to {path}")
    print("Fill in your BoQ lines under 'materials', then run:")
    print(f"    python3 -m wlca_engine assess {path}")
    return 0


def cmd_validate(args) -> int:
    project = load_project(args.project)
    n_blocked = sum(1 for m in project.materials if not m.quantity.is_available)
    print(f"OK: '{project.name}' parsed -- {len(project.materials)} material(s).")
    missing = [f.name for f in project.project_level_fields() if not f.is_available]
    if missing:
        print(f"  Missing RICS project declarations: {', '.join(missing)}")
    if n_blocked:
        print(f"  {n_blocked} material(s) have no quantity and will be blocked "
              "(the engine will ask for them rather than estimate).")
    if not project.annual_energy_kwh.is_available:
        print("  No energy model: B6 will not be calculated and will be raised as a "
              "critical data request.")
    return 0


def _run_and_write(project, store, outdir: Path, change_reason: str, per_round: int):
    result = run(project, build_seed_repository(), store, change_reason=change_reason,
                 requests_per_round=per_round)
    outdir.mkdir(parents=True, exist_ok=True)

    for name, text in generate_all_reports(project, result).items():
        (outdir / f"{name}.md").write_text(text + "\n")
    dump_json(results_to_dict(project, result), outdir / "results.json")
    dump_json(requests_to_dict(result), outdir / "data_requests.json")
    _save_history(store, project.id, outdir)
    return result


def cmd_assess(args) -> int:
    project = load_project(args.project)
    outdir = Path(args.outdir)
    store = _load_history(project.id, outdir)
    reason = args.reason or ("initial baseline" if not store.latest(project.id)
                             else "re-run with no input changes")
    result = _run_and_write(project, store, outdir, reason, args.per_round)

    _print_summary(project, result)
    print(honesty_layer(result.defensibility))
    print()
    print(f"  Reports written to {outdir}/")
    print(f"    technical_wlca.md, executive_brief.md, action_register.md,")
    print(f"    decarbonisation_roadmap.md, results.json, data_requests.json")
    print()
    print("  To answer the round-1 questions, copy the 'answers_skeleton_round_1' block")
    print(f"  from {outdir}/data_requests.json into a file, fill in the values, then run:")
    print(f"    python3 -m wlca_engine answer {args.project} answers.json")
    return 0 if result.qa_report.passed else 2


def cmd_answer(args) -> int:
    project = load_project(args.project)
    outdir = Path(args.outdir)
    store = _load_history(project.id, outdir)
    if not store.latest(project.id):
        print("error: no previous assessment found -- run 'assess' first so there is a "
              "baseline to compare against.", file=sys.stderr)
        return 1

    applied = apply_answers(project, args.answers)
    print(f"Applied {len(applied)} answer(s):")
    for line in applied:
        print(f"    {line}")

    reason = args.reason or f"client supplied {len(applied)} field(s) via {Path(args.answers).name}"
    result = _run_and_write(project, store, outdir, reason, args.per_round)

    _print_summary(project, result)
    if result.change_summary:
        print("  WHAT CHANGED AND WHY")
        print(f"    {result.change_summary.narrative()}")
        moved = sorted(
            (d for d in result.change_summary.material_deltas.items() if abs(d[1]) > 0.001),
            key=lambda kv: abs(kv[1]), reverse=True,
        )
        for mid, delta in moved[:8]:
            print(f"      {mid:<28} {delta:>+10,.1f} tCO2e")
        print()
    print(honesty_layer(result.defensibility))
    print()
    print(f"  Updated reports written to {outdir}/")
    return 0 if result.qa_report.passed else 2


def cmd_benchmark(args) -> int:
    from .benchmark import evaluate_release, load_cases, run_benchmark

    cases = load_cases(args.library)
    report = run_benchmark(cases)
    print(report.summary())
    print()

    previous = None
    prev_path = Path(args.against) if args.against else None
    if prev_path and prev_path.exists():
        from .benchmark import BenchmarkReport, CaseResult
        raw = json.loads(prev_path.read_text())
        previous = BenchmarkReport([
            CaseResult(r["case_id"], r["passed"], r.get("failures", []),
                       r.get("max_relative_error", 0.0))
            for r in raw["results"]
        ])

    decision = evaluate_release(report, previous)
    print(decision.summary())

    if args.save:
        dump_json({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "pass_rate": report.pass_rate,
            "worst_relative_error": report.worst_relative_error,
            "approved": decision.approved,
            "results": [
                {"case_id": r.case_id, "passed": r.passed, "failures": r.failures,
                 "max_relative_error": r.max_relative_error}
                for r in report.results
            ],
        }, Path(args.save))
        print(f"\n  Benchmark record written to {args.save}")

    return 0 if decision.approved else 3


def cmd_autopsy(args) -> int:
    from .autopsy import run_autopsy

    project = load_project(args.project)
    outdir = Path(args.outdir)
    store = _load_history(project.id, outdir)
    result = run(project, build_seed_repository(), store,
                 change_reason="autopsy re-run (not persisted)")

    report = run_autopsy(result)
    print(report.summary())
    if report.findings:
        print()
        print("Findings:")
        for f in report.findings:
            marker = "BLOCKING" if f.blocking else "        "
            print(f"  {marker} [{f.category.value}] {f.material_id}: {f.detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m wlca_engine",
        description="RICS-informed whole life carbon assessment and decarbonisation engine.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("template", help="write a blank project file to fill in")
    p.add_argument("project")
    p.add_argument("--force", action="store_true", help="overwrite an existing file")
    p.set_defaults(func=cmd_template)

    p = sub.add_parser("validate", help="check a project file parses, without calculating")
    p.add_argument("project")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("assess", help="run the assessment and write all reports")
    p.add_argument("project")
    p.add_argument("-o", "--outdir", default="wlca_output")
    p.add_argument("--per-round", type=int, default=10,
                   help="max data requests per round (default 10)")
    p.add_argument("--reason", help="change reason recorded on this version")
    p.set_defaults(func=cmd_assess)

    p = sub.add_parser("answer", help="apply a round of client answers and recalculate")
    p.add_argument("project")
    p.add_argument("answers")
    p.add_argument("-o", "--outdir", default="wlca_output")
    p.add_argument("--per-round", type=int, default=10)
    p.add_argument("--reason", help="change reason recorded on this version")
    p.set_defaults(func=cmd_answer)

    p = sub.add_parser("benchmark",
                       help="run the golden test set and apply the release criteria gate")
    p.add_argument("library", nargs="?", default="golden_cases/library.json")
    p.add_argument("--against", help="previous benchmark JSON, for the regression check")
    p.add_argument("--save", help="write this run's benchmark record to a file")
    p.set_defaults(func=cmd_benchmark)

    p = sub.add_parser("autopsy",
                       help="classify what the engine could not do well on this project")
    p.add_argument("project")
    p.add_argument("-o", "--outdir", default="wlca_output")
    p.set_defaults(func=cmd_autopsy)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ProjectFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
