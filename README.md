# WLCA Data Request Engine

An AI-assisted, RICS-informed Whole Life Carbon Assessment (WLCA) and
decarbonisation decision engine, built around a "Stop / Ask / Proceed"
data request engine: instead of quietly filling every gap with a default,
each missing input is tested for materiality before the system decides to
ask the client, use a disclosed proxy, fall back silently, or block.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design and
how the workflow maps to the code in `wlca_engine/`.

## Quick start

```bash
python3 -m examples.concrete_demo       # reproduces the spec's worked concrete example
python3 -m examples.full_project_demo   # multi-material project, all 4 report views
python3 -m unittest discover -s tests -v
```

No third-party dependencies are required (stdlib only).
