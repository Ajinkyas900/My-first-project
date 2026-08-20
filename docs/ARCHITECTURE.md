# Architecture

`wlca_engine/` implements the AI-assisted, RICS-informed Whole Life Carbon
Assessment and decarbonisation decision engine, with the "Ask for Data"
engine as the core differentiator: **missing data never becomes a silent
default** — every required input is classified into one of four states, and
the decision to ask, use a disclosed proxy, fall back silently, or block is
driven by how much that input could plausibly move the project's result.

## Workflow → module map

| Spec stage | Module |
|---|---|
| Data completeness check (RICS project declarations) | `pipeline._project_level_completeness` |
| Materiality / value-of-information test | `materiality.py` |
| Four data states (verified/estimated/proxy/missing-critical) | `models.DataState` |
| Stop / Ask / Proceed engine, progressive rounds, specific questions | `request_engine.py` |
| EPD/factor selection, representativeness gating, "no source no factor" | `epd_repository.py` |
| Unit conversion (blocks rather than guesses) | `unit_conversion.py` |
| Deterministic A1-A3 … D calculation | `calculation.py` |
| Default scenarios, transport/EoL/service-life tables | `scenarios.py` |
| MEP-specific engine (TM65 hierarchy, refrigerant) | `mep.py` |
| Automated QA / reconciliation | `qa.py` |
| Defensibility score + honesty layer | `confidence.py` |
| Hotspot analysis | `hotspot.py` |
| Decarbonisation engine, impact score, feasibility gates | `decarbonisation.py` |
| Cost-carbon trade-off curve | `cost.py` |
| Assessment versioning, "why did the number change" | `versioning.py` |
| Autopsy engine + failure taxonomy | `autopsy.py` |
| Golden test set + release criteria gate | `benchmark.py` |
| Orchestration (STOP/ASK/PROCEED brain end-to-end) | `pipeline.py` |
| Four report views | `reports.py` |
| Project/answers/results JSON | `project_io.py` |
| Command line interface | `cli.py` |

## Running it

```bash
python3 -m wlca_engine template  project.json           # blank project file to fill in
python3 -m wlca_engine validate  project.json           # check it parses
python3 -m wlca_engine assess    project.json           # run, write reports + requests
python3 -m wlca_engine answer    project.json answers.json   # apply a round, recalculate
python3 -m wlca_engine benchmark                        # golden test set + release gate
python3 -m wlca_engine autopsy   project.json           # classify what went wrong
```

`assess` writes to `wlca_output/`: the four reports as Markdown, plus
`results.json` (machine-readable audit record), `data_requests.json`
(including a pre-filled answers skeleton) and `assessment_history.json`
(the version chain).

## The core loop

1. `assess` computes an `Assessment` from whatever data the project
   currently carries, using the best available EPD, and generates a ranked
   list of `DataRequest`s for fields that are missing *and* material.
2. The client answers a round — an answers JSON keyed by material id.
3. `answer` applies them, produces a new **version** (never overwriting the
   old one), and prints what changed and why.
4. Confidence and hotspots are recomputed each version, so accuracy visibly
   improves as evidence arrives.

## Lifecycle modules

All fifteen RICS modules are calculated and reported separately: A1-A3, A4,
A5, B1–B7, C1–C4, D. Two rules are enforced structurally rather than by
convention:

- **Module D is never netted off.** `Assessment.total_co2e_kg` excludes it
  by construction; it is reported alongside as a separate figure, and QA
  fails if it ever appears inside the total.
- **A blocked module is an omission, not a zero.** It carries
  `MISSING_CRITICAL` with a note saying why, appears in the honesty layer's
  "not calculated" list, and drags the defensibility score down.

## Defensibility scoring

Scoring is done at **module** level, weighted by each module's share of the
total — not by taking each material's worst module. That distinction became
necessary once C1–C4 existed: those are almost always default-scenario
values, so a worst-module rule pegged every material at PROXY permanently
and the score stopped responding to whether A1-A3 and B6 were evidence-backed.
The score answers one question: *what fraction of the reported carbon is
evidence-backed?*

## Deliberate hard rules

- **No source, no factor** — if no approved dataset candidate exists, the
  engine returns `selected=None` rather than fabricating a "typical value".
- **A missing quantity always blocks** — never derived from cost or narrative.
- **A missing unit-conversion parameter always blocks** — density and
  thickness are never assumed. A density *declared by the selected EPD* is
  permitted, because that is a sourced value rather than a guess.
- **Representativeness before factor value** — candidates ranked on
  product/geographic/technological/temporal match, never on which produces
  the lowest number.
- **A high-materiality gap is always asked about**, even when a proxy exists
  to let the calculation proceed meanwhile.
- **A blocked item still asks for what would unblock it.** A blocked item
  contributes 0 kgCO2e, so its computed share is 0 and the materiality test
  would rate every field immaterial — meaning it could never request the
  data that would unblock it. Blocked items therefore bypass the materiality
  test and raise those fields as critical outright.
- **MEP never shares the concrete path** — it runs its own evidence
  hierarchy (product EPD → TM65 → mass proxy → blocked) and its requests
  target the next tier of evidence rather than a generic field list.

## Verification

`golden_cases/library.json` holds manually verified cases: each records the
hand derivation in its `description`, and `benchmark` re-runs them all and
applies the release gate (reproducibility within 0.1%, all cases passing, no
regression against the previous run). Current state: 4/4 passing at 0.0000%
relative error.

This measures **calculation reproducibility, not physical accuracy**. Passing
at 99.9% means the engine computes what it claims to compute, consistently —
not that a building's real footprint is known to 0.1%.

## What is deliberately out of scope

This is a working reference implementation of the workflow and its decision
rules, not a validated production system:

- The EPD library (`seed_data.py`), the default scenarios (`scenarios.py`),
  the intervention library and the materiality sensitivity tables
  (`materiality.FIELD_SENSITIVITY`) are **illustrative seeds**. They are
  plausible orders of magnitude, not sourced from a real EPD programme, and
  every ask/don't-ask decision depends on the sensitivity table — calibrating
  it against a verified benchmark set is the highest-value next step.
- There is no BoQ text-extraction or material-mapping NLP layer.
  `MaterialInput`s are assumed already normalised and mapped.
- The autopsy produces evidence for a human to act on; it does not retrain
  or rewrite rules on its own.
- Final EPD approval, methodology deviation and sign-off remain human
  actions. `SelectionResult.needs_human_approval` is a flag for a human
  workflow to consume, not something the engine auto-resolves.
