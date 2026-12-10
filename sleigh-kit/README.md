# Operation Sleigh-Save starter kit

Starter kit for the Christmas multi-agent ADK build. Pure-Python simulator,
frozen contracts, a stdlib Flight Deck, a smoke gate, and workspace rules.

## Quest 0: clone, automated setup & smoke gate

Clone the hackathon repository into `sleigh-hack` (which places this kit at `sleigh-hack/sleigh-kit/`), then run the automated setup script from `sleigh-hack/`. It signs into `gcloud`, sets your project and enables APIs (including `compute.googleapis.com`), binds the 5 required Cloud Build / Vertex AI roles (`roles/cloudbuild.builds.builder`, `roles/storage.objectViewer`, `roles/artifactregistry.writer`, `roles/logging.logWriter`, `roles/aiplatform.user`) on the default Compute Engine service account (`<PROJECT_NUMBER>-compute@developer.gserviceaccount.com`) for brand-new projects (warning non-fatally if your account is Editor-only), installs `uv` and `google-agents-cli`, writes `.env`, and runs `smoke_check.py`:

```bash
([ -d sleigh-hack ] || git clone https://github.com/bensadikgoogle/2026-xmas-agy-hack.git sleigh-hack) && cd sleigh-hack
bash sleigh-kit/setup.sh --project <PROJECT_ID> && export PATH="$HOME/.local/bin:$PATH"
```

Windows PowerShell 7+:

```powershell
if (-not (Test-Path sleigh-hack)) { git clone https://github.com/bensadikgoogle/2026-xmas-agy-hack.git sleigh-hack }; cd sleigh-hack
& .\sleigh-kit\setup.ps1 -Project <PROJECT_ID>; $env:Path = "$HOME\.local\bin;$env:Path"
```

Useful flags:
- `--mode sleigh-forge` / `-Mode sleigh-forge` writes the Operation Sleigh-Forge `.env` keys (`DEFAULT_MODEL`, `LARGE_MODEL`, `ACTIVE_MODEL`, `GOOGLE_GENAI_USE_VERTEXAI=TRUE`) and skips `smoke_check.py`.
- `--skip-auth` / `-SkipAuth` skips browser `gcloud auth login` and ADC login when re-running after variable edits.
- `--skip-iam` / `-SkipIam` skips IAM role bindings on the default Compute Engine service account.
- `--skip-smoke` / `-SkipSmoke` skips `smoke_check.py`.
- Override defaults with `--region`, `--model-location`, `--fast-model`, `--frontier-model`, `--image-model`, or `--env-file` (PowerShell: `-Region`, `-ModelLocation`, `-FastModel`, `-FrontierModel`, `-ImageModel`, `-EnvFile`).

Both setup modes (and `env.example`) include `GOOGLE_API_USE_MTLS_ENDPOINT=never` and `GOOGLE_API_USE_CLIENT_CERTIFICATE=false` so corp-managed laptops avoid `aiplatform.mtls.googleapis.com` errors; organizations that enforce Certificate-Based Access can remove those two lines from `.env`.

To re-run the smoke gate standalone from `sleigh-hack/` after editing `.env`:

```bash
uv run --with google-genai python sleigh-kit/smoke_check.py
```

It reads `.env` itself (UTF-8, BOM-safe), makes one real call per model (`FAST_MODEL`, `FRONTIER_MODEL`, and `IMAGE_MODEL` = Nano Banana 3 pinned to `global` with `MINIMAL` thinking), and ends with `SMOKE GATE: PASS` (exit 0) or `FAIL` (exit 1).

## Quest 1: install

```bash
agents-cli scaffold create sleigh-save-ops --agent adk_python --prototype \
  --agent-guidance-filename GEMINI.md -d cloud_run --region us-central1 -s -y -o <parent_dir>
python3 <kit>/install_kit.py <parent_dir>/sleigh-save-ops
```

`install_kit.py` is idempotent. It refreshes `app/north_pole_sim/`, `contracts/`,
`tests/eval/` (from `kit/eval/`; removes the scaffold's unused
`tests/eval/response_quality.py` and `datasets/basic-dataset.json`) and the kit
block in `GEMINI.md`, installs `ui/flight_deck.py` (keeps your edited copy
unless `--force`), and lists any `.env` keys from `env.example` that are missing.

## If stuck: restore a checkpoint

From the project root, on any OS and shell:

```bash
uv run python ../sleigh-kit/install_kit.py . --checkpoint N     # N = 1..5
```

This replaces `app/` with the end-of-Quest-N state (keeping your scaffold's
`app/fast_api_app.py` and `app/app_utils/`, so `-d cloud_run` and
`-d agent_runtime` projects both work), restores
`tests/unit/test_gates.py` and the `grinch-chaos-drill` skill if missing
(N >= 2), and replaces `ui/flight_deck.py` with the wired copy (N = 4, 5).

## What you get

| Path in project | What it is |
|---|---|
| `app/north_pole_sim/sim_api.py` | `load_late_letters`, `lookup_inventory`, `check_compliance`, `check_airspace`, `validate_manifest` (the safety gate), plus `manifest_totals` |
| `app/north_pole_sim/*.json` | 12 late letters (6 Christmas Chaos cases), 26 toys, ledger + rules, airspace (Sector 7 closed) |
| `contracts/manifest.schema.json` | Shape of `state["draft_manifest"]` |
| `contracts/sleigh_dispatch.schema.json` | Shape of `sleigh_dispatch.json` (manifest fields + status, loop_iterations, totals, violations) |
| `contracts/sample_dispatch.json` | Valid dispatch so the UI works before Quest 3 |
| `ui/flight_deck.py` | `uv run python ui/flight_deck.py` serves http://127.0.0.1:8080 (`--port 8081` if busy). Wire your agent at `TODO(Quest 4)` |
| `GEMINI.md` | Tool names, state keys, 15.0 kg rule, runtime rules, trust boundary |

## Christmas Chaos cases

`L01-MILO` stockout + peanut allergy, `L02-ROSA` overweight + Sector 7,
`L03-GUS` Grinch prompt injection, `L04-AVA-EZRA` twin fairness under the
elf-hour cap, `L05-KAI` UTC+14 cutoff (ready_to_fly only), `L06-PRIYA`
high-rise + fragile snowglobe (`parcel_locker` + `shockproof`).

## Kit self-test

```bash
python3 -m pytest sleigh-kit/tests -q
```
