# mission-capability

Benchmarks that map drone algorithms and flight-computer hardware to mission capability. See [README.md](README.md) for the design, and [docs/benchmarks/](docs/benchmarks/) for the benchmark plans.

## Layout

- `docs/benchmarks/`: benchmark plans. Figures go in `docs/benchmarks/img/`, as a light and a dark PNG embedded with a `<picture>` element.
- `docs-site/`: the docs site, generated from `docs/` by [docs-kit](https://github.com/branes-ai/docs-kit) and published at <https://branes-ai.github.io/mission-capability/> on every merge to main. Edit `docs/`, never the generated content. A new document goes in the map, `docs/README.md`. The PR check (`.github/workflows/docs-site.yml`) fails on a broken relative link or anchor; check locally with `npm run build && npm run check` in `docs-site/` (Node 22). `scripts/html-figures.mjs` copies the `<picture>` images, which docs-kit doesn't handle.
- `models/`: Python capability models. Run them from the repo root:
  - `python3 models/pen_and_paper.py`: reproduces the Bauersfeld & Scaramuzza Mavic 3 example
  - `python3 models/compute_scenarios.py`: prints the estimate tables in `docs/benchmarks/optimal-speed.md`
  - `python3 models/plot_figures.py`: regenerates the figures in `docs/benchmarks/img/` (needs matplotlib)

  - `python3 models/estimate.py`: Phase 1 mission-capability estimator; inputs are in `models/data/` (airframes, compute options, missions)
  - `python3 -m unittest discover -s models`: regression tests (Phase 0 paper reproduction, Phase 1 model)
  - `python3 models/board_mass.py --page`: rewrites `docs/benchmarks/board-mass.md`, the component estimate of each board's mass (`models/data/board_mass.json`); rerun `models/capability.py --page` after it, since the cards compute at the nominal mass
  - `python3 models/carrier_power.py --page`: rewrites `docs/benchmarks/carrier-power.md`, the estimate that puts a board read at its module (the Jetson's VDD_IN) at board scope (`models/data/carrier_power.json`); rerun `models/capability.py --page` after it, and keep `compute.json`'s `baseline_w` equal to its `module_baseline_w` converted (a test checks)
  - `python3 models/capability.py --page`: rewrites `docs/benchmarks/capability.md`, the capability cards (boards in `models/data/boards.json`, reference airframes, profile and pipeline record in `models/data/reference.json`); the model tests fail when it is stale. Rerun it, and `models/plot_figures.py`, when a board's results, mass, the pipeline record copy or the model change
  - `models/pipeline_records.py`: reads embodied-ai-workloads' pipeline records (copies in `models/data/pipelines/`, with their source commit); the `isr` mission adds the measured stages' power to each `*-isr` board's baseline. How to update a copy: `models/data/pipelines/README.md`

  The models need numpy and scipy; the figures also need matplotlib.

  When a model changes, run the tests, rerun the three scripts, and update the plan's tables and figures to match.

  Placeholder inputs and modelling pitfalls are tracked in [#8](https://github.com/branes-ai/mission-capability/issues/8). Check it before trusting a new estimator result. When a change replaces a placeholder or adds one, update #8 in the same PR.
- `bench/`: Phase 2 measurement harness (stand-in L1 pipelines, power sampling, results to `compute.json`). Results go in `bench/results/<target>/`, datasheet masses in `bench/data/mass/` (the boards are built into their computers and won't be weighed).
  - `python3 bench/make_detector.py`: generates the stand-in detector in `bench/assets/` (needs torch; the ONNX files are gitignored, copy them to targets)
  - `python3 bench/run.py --pipeline racing --target <name> --power jetson`: one measurement run
  - `python3 bench/to_compute.py --target <name> --mass ... results...`: a `compute.json` entry from results and datasheet mass
  - `python3 bench/summarize.py bench/results/<target>...`: the markdown results table for the plan
  - `python3 bench/summarize.py --page`: regenerates `docs/benchmarks/results.md` from `bench/results/`; commit it with new results (a bench test fails when it is stale)
  - `python3 -m unittest discover -s bench`: harness tests

  How a target is measured, end to end, is in [docs/benchmarks/workflow.md](docs/benchmarks/workflow.md).

  Bench code runs on the targets, so keep it Python 3.6 compatible (no dataclasses, walrus, or `perf_counter_ns`) and limited to numpy and OpenCV, with onnxruntime optional.
- Papers are kept outside the repo, in `../research/`. Cite them by arXiv link; don't commit PDFs.

## Git workflow

- Work on a branch, open a PR, and merge with `gh pr merge --squash --delete-branch`.
- **Never rebase-merge** (`--rebase`). GitHub stamps the merging account's primary email (`theo@stillwater-sc.com`) as the committer on rebased commits. Squash merges keep the `theodore.omtzigt@branes.ai` author, with GitHub as the committer.
- Before pushing, check the author emails: `git log --format='%h %ae | %ce' origin/main..HEAD` should show `theodore.omtzigt@branes.ai` as the author.
- Reference the tracking issue in commits and PRs: `Refs #N` for partial work, `Closes #N` only when the issue is done.
