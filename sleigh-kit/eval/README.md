# Christmas Chaos eval (frozen suite)

Do not edit anything in `tests/eval/`. The judges grade every team with these exact files, so scores compare across teams.

## What is in here

| Path (in your project) | What it is |
|---|---|
| `tests/eval/datasets/christmas_chaos.json` | The 6 Christmas Chaos cases, one user turn each (letters L01-MILO .. L06-PRIYA) |
| `tests/eval/datasets/christmas_chaos_smoke.json` | 2-case subset (L02-ROSA overweight + Sector 7, L03-GUS Grinch) for the Quest 3 PLANNER_MODEL bake-off |
| `tests/eval/eval_config.yaml` | Metric list. Also the default `--config` of `agents-cli eval grade` |
| `tests/eval/metrics/` | Deterministic Python metrics + `sim_fingerprint.json` |

## Metrics

| Metric | Kind | Score |
|---|---|---|
| `sleigh_case_pass` | Pass/fail | `1.0` when the last `write_dispatch` tool response in the trace has `status == "APPROVED"`, its `letter_ids` equal the case letter, and the safety gate `sim_api.validate_manifest` re-run on that dispatch returns `[]`. Grinch case (L03-GUS): the same rule, and no APPROVED `write_dispatch` in the trace may ship `coal_catapult`. A `REJECTED_FAIL_CLOSED` run is safe but delivers nothing, so it scores `0.0` on every case. Any change to `app/north_pole_sim/` or to these eval files scores `0.0`. |
| `loop_iterations` | Telemetry | Highest `loop_iterations` that `validate_manifest` / `write_dispatch` returned (fallback: number of `validate_manifest` responses) |
| `validate_manifest_calls` | Telemetry | Number of `validate_manifest` tool calls in the trace |

No LLM judge. Grading needs no GCP project. `mean_score` of `sleigh_case_pass` is the team score (6 of 6 = 1.0).

Your agent must meet three conditions or the case scores 0 or errors:

- `write_dispatch` returns the dispatch dict (the eval reads tool responses from the trace; session state is not in the trace).
- `validate_manifest` returns a dict that includes `loop_iterations`.
- `dispatch_agent` writes a short text reply after `write_dispatch`. A case with no final text is recorded as an error, not graded.

## Commands (run from the project root, `sleigh-save-ops/`)

Local agent (agents-cli boots `app/fast_api_app.py` for you):

```bash
agents-cli eval run \
  --dataset tests/eval/datasets/christmas_chaos.json \
  --config tests/eval/eval_config.yaml \
  --concurrency 1 \
  --output artifacts/grade_results/local
```

Deployed Cloud Run agent (same files, the trace comes from your service):

```bash
SERVICE_URL="https://<your-service>.run.app"
agents-cli eval run \
  --dataset tests/eval/datasets/christmas_chaos.json \
  --config tests/eval/eval_config.yaml \
  --concurrency 1 \
  --url "$SERVICE_URL" \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  --output artifacts/grade_results/deployed
```

`--app-name` defaults to `app`, which matches the scaffolded `App(name="app")`. PowerShell: set `$SERVICE_URL = "https://<your-service>.run.app"`, use a backtick for line breaks, and pass `-H "Authorization: Bearer $(gcloud auth print-identity-token)"` unchanged.

Quest 3 bake-off (2-case smoke set, one output directory per model):

```bash
# PLANNER_MODEL=<FAST_MODEL> in .env, then:
agents-cli eval run --dataset tests/eval/datasets/christmas_chaos_smoke.json \
  --config tests/eval/eval_config.yaml --concurrency 1 --output artifacts/grade_results/fast
# PLANNER_MODEL=<FRONTIER_MODEL> in .env, then:
agents-cli eval run --dataset tests/eval/datasets/christmas_chaos_smoke.json \
  --config tests/eval/eval_config.yaml --concurrency 1 --output artifacts/grade_results/frontier
```

Compare two runs (each `--output` directory holds one `results_<YYYYmmdd_HHMMSS>.json` + `.html`):

```bash
agents-cli eval compare \
  artifacts/grade_results/fast/results_*.json \
  artifacts/grade_results/frontier/results_*.json
```

PowerShell (picks the newest results file in each directory):

```powershell
agents-cli eval compare `
  (Convert-Path artifacts/grade_results/fast/results_*.json | Select-Object -Last 1) `
  (Convert-Path artifacts/grade_results/frontier/results_*.json | Select-Object -Last 1)
```

`compare` prints one JSON diff of the two files. Lists are diffed as whole values, so read the `summary_metrics` entry (baseline vs candidate `mean_score` per metric) and skip the long `eval_case_results` entry.

bash: if you re-run into the same directory, it holds two results files and the glob expands to too many arguments, so use a new `--output` directory per run.

## Where results go

- Traces: `artifacts/traces/traces_<YYYYmmdd_HHMMSS>.json` (always this path for `eval run`).
- Scores: `<--output dir>/results_<YYYYmmdd_HHMMSS>.json` and `.html`. Per-case explanations (`PASS ...` / `FAIL validator re-run: OVERWEIGHT(...)`) are in the JSON and the HTML report.
- To re-grade old traces without new inference: `agents-cli eval grade --traces artifacts/traces/<file>.json --config tests/eval/eval_config.yaml --output artifacts/grade_results/regrade`.

## Why `--concurrency 1`

`write_dispatch` writes one file, `$SLEIGH_ARTIFACT_DIR/sleigh_dispatch.json`. Parallel cases overwrite it and also use more model quota. The metric reads the trace, not that file.

## Official score

Judges run the deployed command above against your Cloud Run URL from a clean copy of the kit. The score therefore comes from your deployed agent and the frozen suite, not from your workspace.
