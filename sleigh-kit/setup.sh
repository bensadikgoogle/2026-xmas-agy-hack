#!/usr/bin/env bash
set -euo pipefail

# Cross-platform automated setup for Operation Sleigh-Save and Operation Sleigh-Forge.
# Compatible with macOS Bash 3.2 (/bin/bash) and Linux Bash.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

MODE="sleigh-save"
PROJECT_ID=""
REGION="us-central1"
MODEL_LOCATION="global"
FAST_MODEL="gemini-4-hydrogen"
FRONTIER_MODEL="gemini-4-carbon"
IMAGE_MODEL="gemini-nano-banana-3"
ENV_FILE=".env"
SKIP_AUTH=0
SKIP_IAM=0
SKIP_SMOKE=0

usage() {
  cat <<'EOF'
Usage: setup.sh --project <PROJECT_ID> [options]

Automates Google Cloud auth/APIs/IAM, uv + google-agents-cli install, .env generation,
and (in sleigh-save mode) the Quest 0 smoke gate.

Required:
  --project <PROJECT_ID>        Google Cloud project ID

Options:
  --mode <sleigh-save|sleigh-forge>
                                Workshop mode (default: sleigh-save)
  --region <REGION>             Deploy region for Cloud Run / agent runtime (default: us-central1)
  --model-location <LOCATION>   Model endpoint location (default: global)
  --fast-model <MODEL>          Fast default model ID (default: gemini-4-hydrogen)
  --frontier-model <MODEL>      Frontier / larger reasoning model ID (default: gemini-4-carbon)
  --image-model <MODEL>         Image model ID for sleigh-save (default: gemini-nano-banana-3)
  --env-file <PATH>             Path to write .env file (default: .env)
  --skip-auth                   Skip browser gcloud auth login & ADC login (useful on re-runs)
  --skip-iam                    Skip IAM role bindings on the default Compute Engine service account
  --skip-smoke                  Skip running smoke_check.py
  -h, --help                    Show this help message and exit
EOF
}

require_value() {
  if [ "$#" -lt 2 ] || [ -z "$2" ]; then
    echo "Error: option '$1' requires a non-empty value." >&2
    echo "" >&2
    usage >&2
    exit 2
  fi
}

has_placeholder() {
  case "$1" in
    *'<'*|*'>'*|*'['*|*']'*) return 0 ;;
    *) return 1 ;;
  esac
}

validate_no_placeholder() {
  _flag="$1"
  _val="$2"
  if [ -z "$_val" ] || has_placeholder "$_val"; then
    echo "Error: $_flag value '$_val' is missing or still contains placeholder characters (<, >, [, ])." >&2
    echo "Replace the placeholder with a real value and re-run." >&2
    echo "" >&2
    usage >&2
    exit 2
  fi
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      require_value "$1" "${2:-}"
      MODE="$2"
      shift 2
      ;;
    --mode=*)
      MODE="${1#*=}"
      require_value "--mode" "$MODE"
      shift
      ;;
    --project)
      require_value "$1" "${2:-}"
      PROJECT_ID="$2"
      shift 2
      ;;
    --project=*)
      PROJECT_ID="${1#*=}"
      require_value "--project" "$PROJECT_ID"
      shift
      ;;
    --region)
      require_value "$1" "${2:-}"
      REGION="$2"
      shift 2
      ;;
    --region=*)
      REGION="${1#*=}"
      require_value "--region" "$REGION"
      shift
      ;;
    --model-location)
      require_value "$1" "${2:-}"
      MODEL_LOCATION="$2"
      shift 2
      ;;
    --model-location=*)
      MODEL_LOCATION="${1#*=}"
      require_value "--model-location" "$MODEL_LOCATION"
      shift
      ;;
    --fast-model)
      require_value "$1" "${2:-}"
      FAST_MODEL="$2"
      shift 2
      ;;
    --fast-model=*)
      FAST_MODEL="${1#*=}"
      require_value "--fast-model" "$FAST_MODEL"
      shift
      ;;
    --frontier-model)
      require_value "$1" "${2:-}"
      FRONTIER_MODEL="$2"
      shift 2
      ;;
    --frontier-model=*)
      FRONTIER_MODEL="${1#*=}"
      require_value "--frontier-model" "$FRONTIER_MODEL"
      shift
      ;;
    --image-model)
      require_value "$1" "${2:-}"
      IMAGE_MODEL="$2"
      shift 2
      ;;
    --image-model=*)
      IMAGE_MODEL="${1#*=}"
      require_value "--image-model" "$IMAGE_MODEL"
      shift
      ;;
    --env-file)
      require_value "$1" "${2:-}"
      ENV_FILE="$2"
      shift 2
      ;;
    --env-file=*)
      ENV_FILE="${1#*=}"
      require_value "--env-file" "$ENV_FILE"
      shift
      ;;
    --skip-auth)
      SKIP_AUTH=1
      shift
      ;;
    --skip-iam)
      SKIP_IAM=1
      shift
      ;;
    --skip-smoke)
      SKIP_SMOKE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: unknown option '$1'." >&2
      echo "" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "$MODE" in
  sleigh-save|sleigh-forge) ;;
  *)
    echo "Error: --mode must be 'sleigh-save' or 'sleigh-forge' (got '$MODE')." >&2
    echo "" >&2
    usage >&2
    exit 2
    ;;
esac

if [ -z "$PROJECT_ID" ]; then
  echo "Error: --project <PROJECT_ID> is required." >&2
  echo "" >&2
  usage >&2
  exit 2
fi

validate_no_placeholder "--project" "$PROJECT_ID"
validate_no_placeholder "--region" "$REGION"
validate_no_placeholder "--model-location" "$MODEL_LOCATION"
validate_no_placeholder "--fast-model" "$FAST_MODEL"
validate_no_placeholder "--frontier-model" "$FRONTIER_MODEL"
validate_no_placeholder "--image-model" "$IMAGE_MODEL"

TMP_ENV=""
cleanup() {
  if [ -n "$TMP_ENV" ] && [ -e "$TMP_ENV" ]; then
    rm -f "$TMP_ENV"
  fi
}
trap cleanup EXIT

echo "[1/5] Configuring Google Cloud SDK & enabling APIs for project '$PROJECT_ID'..."
if ! command -v gcloud >/dev/null 2>&1; then
  echo "Error: 'gcloud' CLI is not installed or not on PATH." >&2
  echo "Install the Google Cloud CLI first: https://cloud.google.com/sdk/docs/install" >&2
  exit 1
fi

if [ "$SKIP_AUTH" -eq 0 ]; then
  gcloud auth login
else
  echo "Skipping 'gcloud auth login' (--skip-auth)."
fi

if [ "$SKIP_AUTH" -eq 1 ]; then
  gcloud auth application-default set-quota-project "$PROJECT_ID"
fi
gcloud config set project "$PROJECT_ID"
gcloud services enable \
  aiplatform.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  compute.googleapis.com \
  --project "$PROJECT_ID"

if [ "$SKIP_IAM" -eq 0 ]; then
  PROJECT_NUMBER=""
  if PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')" && [ -n "$PROJECT_NUMBER" ]; then
    COMPUTE_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
    echo "Granting Cloud Build / Vertex AI roles to ${COMPUTE_SA}..."
    for _role in \
      roles/cloudbuild.builds.builder \
      roles/storage.objectViewer \
      roles/artifactregistry.writer \
      roles/logging.logWriter \
      roles/aiplatform.user; do
      if ! gcloud projects add-iam-policy-binding "$PROJECT_ID" \
        --member="serviceAccount:${COMPUTE_SA}" \
        --role="$_role" \
        --condition=None \
        --quiet >/dev/null; then
        echo "Warning: Could not grant ${_role} to ${COMPUTE_SA} (likely insufficient IAM permissions, e.g. Editor-only)." >&2
        echo "Warning: If Cloud Run builds fail with a 403 storage.objects.get error on run-sources-*, ask a project admin to grant roles/cloudbuild.builds.builder, roles/storage.objectViewer, roles/artifactregistry.writer, roles/logging.logWriter, and roles/aiplatform.user to ${COMPUTE_SA}." >&2
        break
      fi
    done
  else
    echo "Warning: Could not resolve projectNumber for '${PROJECT_ID}'; skipping Compute Engine default service account IAM bindings." >&2
  fi
else
  echo "Skipping Compute Engine default service account IAM bindings (--skip-iam)."
fi

if [ "$SKIP_AUTH" -eq 0 ]; then
  gcloud auth application-default login
  gcloud auth application-default set-quota-project "$PROJECT_ID"
else
  echo "Skipping 'gcloud auth application-default login' (--skip-auth)."
fi

echo "[2/5] Installing uv & google-agents-cli..."
export PATH="$HOME/.local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  if ! command -v curl >/dev/null 2>&1; then
    echo "Error: 'uv' is not installed and 'curl' is missing so auto-install cannot run." >&2
    echo "Install uv manually: https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
  fi
  echo "uv not found; installing via https://astral.sh/uv/install.sh ..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  if ! command -v uv >/dev/null 2>&1 && [ -d "$HOME/.cargo/bin" ]; then
    export PATH="$HOME/.cargo/bin:$PATH"
  fi
  if ! command -v uv >/dev/null 2>&1; then
    echo "Error: 'uv' install finished but 'uv' is still not on PATH." >&2
    echo "Add \$HOME/.local/bin to PATH and re-run with --skip-auth." >&2
    exit 1
  fi
fi

uv tool install --upgrade google-agents-cli
if ! uv tool update-shell; then
  echo "Warning: 'uv tool update-shell' exited non-zero; ensure \$HOME/.local/bin is on PATH." >&2
fi
agents-cli setup --skip-auth
agents-cli --version

echo "[3/5] Writing $ENV_FILE (mode: $MODE)..."
ENV_DIR="$(dirname "$ENV_FILE")"
mkdir -p "$ENV_DIR"
TMP_ENV="$(mktemp "${ENV_DIR}/.env.tmp.XXXXXX")"

if [ "$MODE" = "sleigh-save" ]; then
  cat > "$TMP_ENV" <<EOF
GOOGLE_GENAI_USE_ENTERPRISE=TRUE
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=${MODEL_LOCATION}
DEPLOY_REGION=${REGION}
FAST_MODEL=${FAST_MODEL}
FRONTIER_MODEL=${FRONTIER_MODEL}
PLANNER_MODEL=${FRONTIER_MODEL}
IMAGE_MODEL=${IMAGE_MODEL}
SLEIGH_ARTIFACT_DIR=artifacts
ENABLE_GENMEDIA=false
# Avoid aiplatform.mtls.googleapis.com errors on corp-managed laptops (remove if your org enforces Certificate-Based Access)
GOOGLE_API_USE_MTLS_ENDPOINT=never
GOOGLE_API_USE_CLIENT_CERTIFICATE=false
EOF
else
  cat > "$TMP_ENV" <<EOF
GOOGLE_GENAI_USE_ENTERPRISE=TRUE
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=${MODEL_LOCATION}
DEPLOY_REGION=${REGION}
DEFAULT_MODEL=${FAST_MODEL}
LARGE_MODEL=${FRONTIER_MODEL}
ACTIVE_MODEL=${FAST_MODEL}
# Avoid aiplatform.mtls.googleapis.com errors on corp-managed laptops (remove if your org enforces Certificate-Based Access)
GOOGLE_API_USE_MTLS_ENDPOINT=never
GOOGLE_API_USE_CLIENT_CERTIFICATE=false
# Optional: only set JUDGE_MODEL if you add a custom LLM judge; pick a neutral model (e.g. gemini-4-neon) rather than a candidate model
# JUDGE_MODEL=gemini-4-neon
EOF
fi

mv "$TMP_ENV" "$ENV_FILE"
TMP_ENV=""
echo "Wrote $ENV_FILE."

if [ "$MODE" = "sleigh-save" ]; then
  echo "[4/5] Running Quest 0 smoke gate..."
else
  echo "[4/5] Skipping Sleigh-Save smoke gate (--mode $MODE; run Block 0B model ping next)..."
fi
if [ "$MODE" = "sleigh-save" ] && [ "$SKIP_SMOKE" -eq 0 ] && [ -f "$SCRIPT_DIR/smoke_check.py" ]; then
  export GOOGLE_API_USE_MTLS_ENDPOINT=never
  export GOOGLE_API_USE_CLIENT_CERTIFICATE=false
  uv run --with google-genai python "$SCRIPT_DIR/smoke_check.py" --env-file "$ENV_FILE"
elif [ "$SKIP_SMOKE" -eq 1 ]; then
  echo "Skipped smoke_check.py (--skip-smoke)."
elif [ "$MODE" != "sleigh-save" ]; then
  echo "Skipped smoke_check.py (mode is '$MODE')."
else
  echo "Skipped smoke_check.py ($SCRIPT_DIR/smoke_check.py not found)."
fi

echo "[5/5] Setup complete!"
echo "============================================================"
echo "  Mode:           $MODE"
echo "  Project:        $PROJECT_ID"
echo "  Deploy region:  $REGION"
echo "  Model location: $MODEL_LOCATION"
echo "  Env file:       $ENV_FILE"
echo "============================================================"
echo "Reminder: ensure \$HOME/.local/bin is on PATH in your current shell:"
echo '  export PATH="$HOME/.local/bin:$PATH"'
echo "(or open a new terminal window before running agents-cli)."
