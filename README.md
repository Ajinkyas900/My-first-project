# WLCA Data Request Engine

An AI-assisted, RICS-informed Whole Life Carbon Assessment (WLCA) and
decarbonisation decision engine, built around a "Stop / Ask / Proceed" data
request engine: instead of quietly filling every gap with a default, each
missing input is tested for materiality before the system decides to ask the
client, use a disclosed proxy, fall back silently, or block.

No third-party dependencies — Python 3.11+, standard library only.

## Run it

```bash
# 1. Create a project file and fill in your BoQ lines
python3 -m wlca_engine template project.json

# 2. Check it parses
python3 -m wlca_engine validate project.json

# 3. Run the assessment
python3 -m wlca_engine assess project.json
```

That writes to `wlca_output/`:

| File | For |
|---|---|
| `technical_wlca.md` | the assessor — full audit trail, every factor and assumption |
| `executive_brief.md` | director / client — headline, hotspots, cost-carbon trade-off |
| `action_register.md` | PM — outstanding data requests and specification changes |
| `decarbonisation_roadmap.md` | sustainability lead — avoid→reduce→…→residual pathway |
| `results.json` | machine-readable audit record |
| `data_requests.json` | the questions, plus a pre-filled answers skeleton |

### Answering a round

`assess` prints the round-1 questions and writes an `answers_skeleton_round_1`
block into `data_requests.json`. Copy it into a file, fill in what you know:

```json
{
  "*project*":       { "annual_energy_kwh": 2100000, "grid_factor_kg_per_kwh": 0.71 },
  "mat-concrete-01": { "grade": "C40/50", "manufacturer_epd": "Supplier X" }
}
```

```bash
python3 -m wlca_engine answer project.json answers.json
```

This produces a **new version** — the previous one is never overwritten — and
tells you exactly why the number moved:

```
Result decreased from 1886 to 1598 tCO2e (-288 tCO2e, -15.3%) between v1 and v2.
  mat-concrete-01     -288.0 tCO2e
```

Repeat until the defensibility level is good enough for the decision you need
to make. Leave a field out and the engine will keep asking for it if it's
material, or quietly use a disclosed default if it isn't.

### Other commands

```bash
python3 -m wlca_engine benchmark          # golden test set + release criteria gate
python3 -m wlca_engine autopsy project.json   # classify what the engine did poorly
```

## What it will not do

These are enforced in code, not by convention:

- **Invent a carbon factor.** No approved dataset → no number. It says so.
- **Derive a quantity from cost.** A cost-only BoQ line is blocked and asked about.
- **Guess a density or thickness** to make a unit conversion work.
- **Prefer the lowest-carbon EPD.** Candidates rank on geographic /
  technological / temporal / product representativeness first.
- **Net module D off the headline figure.** It's reported separately; QA
  fails if it ever leaks into the total.
- **Report a blocked module as zero.** It's reported as *not calculated*,
  and it drags the confidence score down until it's resolved.

## Reading the output

Two numbers matter more than the total:

**Defensibility** — what fraction of the reported carbon is evidence-backed,
banded as screening / design / specification / verified. This is not a claim
about physical accuracy; it's a claim about reproducibility and evidence.

**The honesty layer** — what we know, what we estimate, what rests on
proxies, what is missing and blocked, and which single data request would
most improve the answer.

## Development

```bash
python3 -m unittest discover -s tests -v   # 78 tests
python3 -m examples.concrete_demo          # the spec's worked concrete example
python3 -m examples.full_project_demo      # multi-material, all modules, all reports
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the design, the
lifecycle module rules, and an explicit list of what is seed data that needs
calibrating before production use.
