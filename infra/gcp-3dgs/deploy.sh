#!/usr/bin/env bash
# Idempotent GCP deployment script for Option A:
# Cloud Run Jobs (1x NVIDIA L4 24GB GPU, europe-west4) for Video -> 3DGS (.spz) reconstruction.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${REGION:-europe-west4}"
INSTALL_ML_BACKENDS="${INSTALL_ML_BACKENDS:-0}"
FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-http://localhost:5173}"
REPO_NAME="${REPO_NAME:-sitecheck-3dgs}"
JOB_NAME="${JOB_NAME:-sitecheck-3dgs-worker}"
SA_NAME="${SA_NAME:-sitecheck-3dgs-worker}"
WORKER_SA="${WORKER_SA:-}"
DEFAULT_TAG="$(git -C "${SCRIPT_DIR}" rev-parse --short HEAD 2>/dev/null || date -u +%Y%m%d%H%M%S)"
IMAGE_TAG="${IMAGE_TAG:-${DEFAULT_TAG}}"

log() {
  printf '\n\033[1;34m[sitecheck-3dgs]\033[0m %s\n' "$*"
}

warn() {
  printf '\033[1;33m[WARN]\033[0m %s\n' "$*" >&2
}

fail() {
  printf '\n\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2
  exit 1
}

# 1. Validate gcloud authentication, active project, and scopes
log "Validating gcloud CLI authentication and project..."
command -v gcloud >/dev/null 2>&1 || fail "gcloud CLI is not installed."

if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  fail "PROJECT_ID is not set. Export PROJECT_ID=<your-gcp-project> or run: gcloud config set project <your-gcp-project>"
fi

ACTIVE_ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -n 1 || true)"
if [[ -z "${ACTIVE_ACCOUNT}" ]]; then
  fail "No active gcloud account found. Run: gcloud auth login"
fi

PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)' 2>/dev/null || true)"
if [[ -z "${PROJECT_NUMBER}" ]]; then
  fail "Cannot describe project '${PROJECT_ID}' as '${ACTIVE_ACCOUNT}'. Check IAM permissions or re-authenticate with full cloud-platform scope: gcloud auth login"
fi

BUCKET_PREFIX="${BUCKET_PREFIX:-${PROJECT_ID}-sitecheck-3dgs}"
RAW_BUCKET="${BUCKET_PREFIX}-raw"
SCENES_BUCKET="${BUCKET_PREFIX}-scenes"
WEIGHTS_BUCKET="${BUCKET_PREFIX}-weights"
SA_EMAIL="${WORKER_SA:-${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com}"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/sitecheck-3dgs-worker:${IMAGE_TAG}"

if [[ "${IMAGE_TAG}" == "latest" ]]; then
  fail "Refusing to deploy mutable image tag 'latest'. Set IMAGE_TAG to an immutable git SHA or version tag."
fi

if [[ ! "${FRONTEND_ORIGIN}" =~ ^https?://[^[:space:]\"\'\\]+$ ]]; then
  fail "Invalid FRONTEND_ORIGIN '${FRONTEND_ORIGIN}'. Expected an http:// or https:// origin."
fi

GENERATED_WEBHOOK_SECRET=0
if [[ -z "${WEBHOOK_SECRET:-}" ]]; then
  GENERATED_WEBHOOK_SECRET=1
  if command -v openssl >/dev/null 2>&1; then
    WEBHOOK_SECRET="$(openssl rand -hex 24)"
  else
    WEBHOOK_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  fi
fi

log "Configuration:"
echo "  PROJECT_ID:          ${PROJECT_ID}"
echo "  REGION:              ${REGION}"
echo "  RAW_BUCKET:          gs://${RAW_BUCKET}"
echo "  SCENES_BUCKET:       gs://${SCENES_BUCKET}"
echo "  WEIGHTS_BUCKET:      gs://${WEIGHTS_BUCKET}"
echo "  IMAGE_URI:           ${IMAGE_URI}"
echo "  INSTALL_ML_BACKENDS: ${INSTALL_ML_BACKENDS}"
echo "  FRONTEND_ORIGIN:     ${FRONTEND_ORIGIN}"

# Temporary directory for bucket lifecycle & CORS JSON configs
TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

# 2. Enable required GCP APIs (gracefully handle restricted serviceusage permissions)
log "Checking / enabling required GCP APIs..."
REQUIRED_APIS=(
  run.googleapis.com
  artifactregistry.googleapis.com
  cloudbuild.googleapis.com
  storage.googleapis.com
  iam.googleapis.com
  iamcredentials.googleapis.com
)
ENABLED_APIS="$(gcloud services list --enabled --project="${PROJECT_ID}" --format='value(config.name)' 2>/dev/null || true)"
MISSING_APIS=()
for api in "${REQUIRED_APIS[@]}"; do
  if ! grep -Fxq "${api}" <<< "${ENABLED_APIS}"; then
    MISSING_APIS+=("${api}")
  fi
done

if [[ ${#MISSING_APIS[@]} -eq 0 ]]; then
  echo "  All required APIs are already enabled."
else
  if ! gcloud services enable "${MISSING_APIS[@]}" \
    --project="${PROJECT_ID}" \
    --quiet 2>&1; then
    warn "Could not enable APIs (${MISSING_APIS[*]}) — likely missing serviceusage.services.enable permission. Continuing assuming required APIs are pre-enabled by project admins."
  fi
fi

# 3. Create Artifact Registry Docker repo (idempotent)
log "Ensuring Artifact Registry repository '${REPO_NAME}' exists in ${REGION}..."
if ! gcloud artifacts repositories describe "${REPO_NAME}" \
  --location="${REGION}" \
  --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${REPO_NAME}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="Remote Site Check 3D Gaussian Splatting worker images" \
    --project="${PROJECT_ID}" \
    --quiet
else
  echo "  Repository '${REPO_NAME}' already exists."
fi

# 4. Create 3 GCS buckets with uniform bucket-level access, lifecycle & CORS
ensure_bucket() {
  local bucket_name="$1"
  if ! gcloud storage buckets describe "gs://${bucket_name}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud storage buckets create "gs://${bucket_name}" \
      --project="${PROJECT_ID}" \
      --location="${REGION}" \
      --uniform-bucket-level-access \
      --public-access-prevention \
      --quiet
  else
    echo "  Bucket gs://${bucket_name} already exists."
    gcloud storage buckets update "gs://${bucket_name}" \
      --uniform-bucket-level-access \
      --quiet
  fi
}

log "Ensuring GCS buckets exist in ${REGION}..."
ensure_bucket "${RAW_BUCKET}"
ensure_bucket "${SCENES_BUCKET}"
ensure_bucket "${WEIGHTS_BUCKET}"

# Build deduplicated CORS origins list safely using jq or python3 (never raw string interpolation)
if command -v jq >/dev/null 2>&1; then
  ORIGINS_JSON="$(jq -cn --arg origin "${FRONTEND_ORIGIN}" '(["http://localhost:5173", $origin] | unique)')"
else
  ORIGINS_JSON="$(FRONTEND_ORIGIN="${FRONTEND_ORIGIN}" python3 -c 'import json, os; origins = ["http://localhost:5173"]; o = os.environ["FRONTEND_ORIGIN"]; origins.append(o) if o not in origins else None; print(json.dumps(origins))')"
fi

cat > "${TMP_DIR}/raw-lifecycle.json" <<'EOF'
{
  "rule": [
    {
      "action": { "type": "Delete" },
      "condition": { "age": 3 }
    }
  ]
}
EOF

cat > "${TMP_DIR}/raw-cors.json" <<EOF
[
  {
    "origin": ${ORIGINS_JSON},
    "method": ["PUT", "GET", "HEAD", "OPTIONS"],
    "responseHeader": ["Content-Type", "Content-Length", "ETag", "x-goog-resumable"],
    "maxAgeSeconds": 3600
  }
]
EOF

cat > "${TMP_DIR}/scenes-cors.json" <<EOF
[
  {
    "origin": ${ORIGINS_JSON},
    "method": ["GET", "HEAD", "OPTIONS"],
    "responseHeader": ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag"],
    "maxAgeSeconds": 3600
  }
]
EOF

log "Applying lifecycle (3-day auto-delete) and CORS policies..."
gcloud storage buckets update "gs://${RAW_BUCKET}" \
  --lifecycle-file="${TMP_DIR}/raw-lifecycle.json" \
  --cors-file="${TMP_DIR}/raw-cors.json" \
  --quiet

gcloud storage buckets update "gs://${SCENES_BUCKET}" \
  --cors-file="${TMP_DIR}/scenes-cors.json" \
  --quiet

# 5. Resolve runtime Service Account and bind least-privilege GCS permissions
#    Handles restricted hackathon/Editor IAM where SA creation or setIamPolicy is denied.
bind_bucket_iam() {
  local bucket="$1"
  local role="$2"
  local member="$3"
  gcloud storage buckets add-iam-policy-binding "gs://${bucket}" \
    --member="serviceAccount:${member}" \
    --role="${role}" \
    --quiet >/dev/null 2>&1
}

if [[ -n "${WORKER_SA}" ]]; then
  log "Using explicitly provided WORKER_SA: ${SA_EMAIL}"
  if ! bind_bucket_iam "${RAW_BUCKET}" "roles/storage.objectViewer" "${SA_EMAIL}" \
    || ! bind_bucket_iam "${SCENES_BUCKET}" "roles/storage.objectUser" "${SA_EMAIL}" \
    || ! bind_bucket_iam "${WEIGHTS_BUCKET}" "roles/storage.objectViewer" "${SA_EMAIL}"; then
    warn "Could not update bucket IAM bindings for ${SA_EMAIL} (insufficient setIamPolicy permissions); ensure ${SA_EMAIL} already has least-privilege access to raw/scenes/weights buckets."
  fi
else
  log "Ensuring dedicated least-privilege runtime Service Account '${SA_EMAIL}' exists..."
  if ! gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    if gcloud iam service-accounts create "${SA_NAME}" \
      --display-name="SiteCheck 3DGS Cloud Run Job Worker" \
      --project="${PROJECT_ID}" \
      --quiet >/dev/null 2>&1; then
      sleep 5
    else
      fail "Cannot create dedicated Service Account '${SA_EMAIL}' (restricted IAM). Refusing to fall back to the over-privileged Default Compute Engine SA. Ask a project admin to provision '${SA_EMAIL}' and re-run with WORKER_SA='${SA_EMAIL}'."
    fi
  else
    echo "  Service Account '${SA_EMAIL}' already exists."
  fi

  log "Granting least-privilege GCS bucket permissions to ${SA_EMAIL}..."
  if ! bind_bucket_iam "${RAW_BUCKET}" "roles/storage.objectViewer" "${SA_EMAIL}" \
    || ! bind_bucket_iam "${SCENES_BUCKET}" "roles/storage.objectUser" "${SA_EMAIL}" \
    || ! bind_bucket_iam "${WEIGHTS_BUCKET}" "roles/storage.objectViewer" "${SA_EMAIL}"; then
    fail "Bucket IAM policy binding denied for '${SA_EMAIL}' (missing storage.buckets.setIamPolicy). Refusing to fall back to the Default Compute Engine SA. Grant roles/storage.objectViewer on raw/weights and roles/storage.objectUser on scenes, then re-run with WORKER_SA='${SA_EMAIL}'."
  fi
fi
echo "  Runtime Service Account: ${SA_EMAIL}"

# 6. Build and push container remotely with Cloud Build
log "Submitting remote Cloud Build (INSTALL_ML_BACKENDS=${INSTALL_ML_BACKENDS})..."
gcloud builds submit "${SCRIPT_DIR}/worker" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --config="${SCRIPT_DIR}/worker/cloudbuild.yaml" \
  --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_TAG=${IMAGE_TAG},_INSTALL_ML_BACKENDS=${INSTALL_ML_BACKENDS}" \
  --quiet

# 7. Create or update Cloud Run Job with 1x NVIDIA L4 GPU + read-only weights GCS mount
log "Deploying Cloud Run Job '${JOB_NAME}' in ${REGION} with 1x NVIDIA L4 GPU..."
gcloud run jobs deploy "${JOB_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --image="${IMAGE_URI}" \
  --gpu=1 \
  --gpu-type=nvidia-l4 \
  --no-gpu-zonal-redundancy \
  --cpu=4 \
  --memory=16Gi \
  --task-timeout=3600s \
  --max-retries=1 \
  --service-account="${SA_EMAIL}" \
  --add-volume="name=weights,type=cloud-storage,bucket=${WEIGHTS_BUCKET},readonly=true" \
  --add-volume-mount="volume=weights,mount-path=/mnt/weights" \
  --set-env-vars="WEIGHTS_DIR=/mnt/weights,WEIGHTS_BUCKET=${WEIGHTS_BUCKET},PIPELINE_PRESET=fast,BACKEND_ENGINE=auto" \
  --quiet

# 8. Write FastAPI backend .env snippet safely (never echo webhook secret in plaintext logs)
SECRET_ENV_FILE="$(mktemp "${TMPDIR:-/tmp}/sitecheck-3dgs-env.XXXXXX")"
chmod 600 "${SECRET_ENV_FILE}"
cat > "${SECRET_ENV_FILE}" <<EOF
# --- SiteCheck 3DGS GCP Cloud Run Jobs ---
GCP_PROJECT_ID=${PROJECT_ID}
GCP_REGION=${REGION}
GCP_3DGS_RAW_BUCKET=${RAW_BUCKET}
GCP_3DGS_SCENES_BUCKET=${SCENES_BUCKET}
GCP_3DGS_WEIGHTS_BUCKET=${WEIGHTS_BUCKET}
GCP_3DGS_JOB_NAME=${JOB_NAME}
GCP_3DGS_WEBHOOK_SECRET=${WEBHOOK_SECRET}
EOF

log "Deployment complete! Add these non-secret variables to your FastAPI backend .env:"
cat <<EOF

# --- SiteCheck 3DGS GCP Cloud Run Jobs ---
GCP_PROJECT_ID=${PROJECT_ID}
GCP_REGION=${REGION}
GCP_3DGS_RAW_BUCKET=${RAW_BUCKET}
GCP_3DGS_SCENES_BUCKET=${SCENES_BUCKET}
GCP_3DGS_WEIGHTS_BUCKET=${WEIGHTS_BUCKET}
GCP_3DGS_JOB_NAME=${JOB_NAME}
GCP_3DGS_WEBHOOK_SECRET=<redacted; see ${SECRET_ENV_FILE}>
EOF

if [[ "${GENERATED_WEBHOOK_SECRET}" -eq 1 ]]; then
  echo ""
  echo "  A new webhook secret was generated and saved (mode 0600) to: ${SECRET_ENV_FILE}"
  echo "  Copy it into your backend .env / Secret Manager, then remove the temporary file."
else
  echo ""
  echo "  Full configuration (including your provided WEBHOOK_SECRET) saved (mode 0600) to: ${SECRET_ENV_FILE}"
fi
