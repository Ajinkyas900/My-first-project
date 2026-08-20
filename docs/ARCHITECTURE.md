# Architecture

This package (`wlca_engine/`) implements the AI-assisted, RICS-informed
Whole Life Carbon Assessment (WLCA) and decarbonisation decision engine
described in the product spec, with the "Ask for Data" engine as the core
differentiator: **missing data never becomes a silent default** -- every
required input is classified into one of four states, and the decision to
ask, use a disclosed proxy, fall back silently, or block is driven by how
much that input could plausibly move the project's result.

## Workflow -> module map

| Spec stage | Module |
|---|---|
| Data completeness check (RICS project declarations) | `pipeline._project_level_completeness` |
| Materiality / value-of-information test | `materiality.py` |
| Four data states (verified/estimated/proxy/missing-critical) | `models.DataState` |
| Stop / Ask / Proceed engine, progressive rounds, specific questions | `request_engine.py` |
| EPD/factor selection, representativeness gating, "no source no factor" | `epd_repository.py` |
| Unit conversion (blocks rather than guesses) | `unit_conversion.py` |
| Deterministic A1-A3/A4/B calculation, modules kept separate | `calculation.py` |
| Automated QA / reconciliation | `qa.py` |
| Defensibility score + honesty layer | `confidence.py` |
| Hotspot analysis | `hotspot.py` |
| Decarbonisation engine, impact score, cost-carbon narrative | `decarbonisation.py` |
| Assessment versioning, "why did the number change" | `versioning.py` |
| Orchestration (STOP/ASK/PROCEED brain end-to-end) | `pipeline.py` |
| Four report views (technical / executive / action register / roadmap) | `reports.py` |
| Seed EPD dataset (illustrative) | `seed_data.py` |

## The core loop

1. `pipeline.run(project, epd_repo, store)` computes an `Assessment` from
   whatever data the `Project`'s materials currently carry, using the best
   available EPD (approved generic proxy if nothing more specific is
   approved), and generates a ranked, prioritised list of `DataRequest`s for
   the fields that are missing *and* material to the result.
2. The client answers a round of requests -- this is modelled by mutating
   `MaterialInput.fields` in place (`material.set(DataField(...))`).
3. Calling `pipeline.run()` again produces a new `Assessment` **version**
   (never overwrites the old one). `AssessmentStore.diff()` explains what
   changed and why (`ChangeSummary.narrative()`).
4. `confidence.compute_defensibility()` and `hotspot.analyse_hotspots()` run
   on every version, so confidence visibly improves as evidence arrives.
5. `decarbonisation.recommend_for_hotspots()` turns avoidable hotspots into
   gated, ranked recommendations; `reports.generate_all_reports()` renders
   the four audience-specific views from one `PipelineResult`.

## Deliberate hard rules

- **No source, no factor** (`epd_repository.select_factor`): if no EPD/proxy
  candidate exists for a product family, the engine returns `selected=None`
  rather than fabricating a "typical value".
- **A missing quantity always blocks** (`materiality.missing_quantity_is_always_critical`):
  no physical quantity is ever derived from cost or narrative text alone.
- **A missing unit-conversion parameter always blocks**
  (`unit_conversion.MissingConversionData`): density/thickness are never
  assumed.
- **Representativeness before factor value**
  (`epd_repository._score_product/_score_geographic/...`): candidates are
  ranked on geographic/technological/temporal/product match, never on which
  one produces the lowest carbon number.
- **A high-materiality gap is always asked about**, even when an approved
  proxy exists to let the calculation proceed meanwhile
  (`request_engine.decide_field`) -- this is what section 9 of the spec's
  worked concrete example demonstrates.
- **Modules are never collapsed**: `MaterialResult`/`ModuleResult` always
  keep A1-A3/A4/B/C separate; `qa.run_qa` treats a missing-critical module
  reporting a non-zero value as an error.

## What's deliberately out of scope / simplified for this codebase

This is a working reference implementation of the workflow and its
decision rules, not a production system:

- The EPD library (`seed_data.py`) and intervention library
  (`decarbonisation.INTERVENTION_LIBRARY`) are small, illustrative seeds --
  a real deployment sources these from governed, versioned datasets (spec
  section 34) and calibrates the materiality sensitivity tables
  (`materiality.FIELD_SENSITIVITY`) against the golden test set (spec
  section 39).
- There is no BoQ-text-extraction or material/element-mapping NLP layer --
  `MaterialInput`s are assumed already normalised and mapped, per the spec's
  own pipeline (BoQ normalisation and mapping happen upstream of this
  engine).
- The "autopsy" / cross-project learning loop (spec section 36-38) and the
  scheduled EPD freshness-check process (section 34) are modelled as
  data structures and functions (`epd_repository.assess_dataset_update`)
  but not wired to a scheduler or external data feed.
- Final EPD approval, methodology deviation and sign-off remain explicitly
  human actions (spec section 41) -- `SelectionResult.needs_human_approval`
  is a flag for a human workflow to consume, not something this codebase
  auto-resolves.

## Running it

```bash
python3 -m examples.concrete_demo       # reproduces spec section 9 exactly
python3 -m examples.full_project_demo   # multi-material project, all 4 reports
python3 -m unittest discover -s tests -v
```
