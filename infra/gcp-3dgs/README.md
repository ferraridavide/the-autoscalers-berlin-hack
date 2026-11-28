# GCP Cloud Run Jobs 3DGS Worker (`infra/gcp-3dgs`)

Option A GPU infrastructure for **Remote Site Check** video-to-3D Gaussian Splatting (`.spz`) reconstruction on **Google Cloud Run Jobs** with **1x NVIDIA L4 (24 GB)** in `europe-west4`.

## Architecture

1. Browser uploads raw site-tour video via signed `PUT` URL to `gs://<prefix>-raw` (auto-deleted after 3 days).
2. FastAPI triggers Cloud Run Job `sitecheck-3dgs-worker` with per-execution env vars (`JOB_ID`, `AUDIT_ID`, `ZONE_NAME`, `PIPELINE_PRESET`, `INPUT_VIDEO_GCS_URI`, `OUTPUT_GCS_PREFIX`, `WEBHOOK_URL`, `WEBHOOK_SECRET`).
3. The worker extracts sharp keyframes (~2 fps via Laplacian variance), runs 3DGS reconstruction (`anysplat` for `fast`, `DA3-LARGE-1.1` + `DA3METRIC-LARGE` + `gsplat` for `quality`, or `pointcloud_fallback` when weights are not mounted yet), compresses `scene.ply` -> `scene.spz` (`@playcanvas/splat-transform` with pure-Python SPZ v2 fallback), uploads `scene.spz`, `thumbnail.jpg`, and `metadata.json` to `gs://<prefix>-scenes`, and posts progress/completion webhooks.

## 1. Check L4 GPU Quota

Cloud Run Jobs with NVIDIA L4 GPUs in `europe-west4` require `NvidiaL4GpuAllocPerProjectRegion >= 1` (and `--no-gpu-zonal-redundancy` is enabled by default so only 1 GPU quota unit is needed):

```bash
PROJECT_ID=$(gcloud config get-value project)

gcloud alpha services quota list \
  --service=run.googleapis.com \
  --consumer="projects/${PROJECT_ID}" \
  --filter="metric:nvidia_l4 OR metric:NvidiaL4GpuAllocPerProjectRegion" \
  --format="table(metric, consumerQuotaLimits.quotaBuckets.effectiveLimit)"
```

You can also inspect quotas directly in Cloud Console under **IAM & Admin -> Quotas & System Limits** filtering for `NvidiaL4GpuAllocPerProjectRegion` in `europe-west4`.

## 2. Deploy with `deploy.sh`

### Fast smoke-test build (`INSTALL_ML_BACKENDS=0`, default)
Builds quickly on Cloud Build (no local Docker needed) and runs end-to-end immediately with `pointcloud_fallback` + `splat-transform`:

```bash
cd infra/gcp-3dgs
PROJECT_ID=<your-gcp-project> REGION=europe-west4 ./deploy.sh
```

### Full GPU ML backend build (`INSTALL_ML_BACKENDS=1`)
Includes `AnySplat`, `Depth Anything 3` (`DA3-LARGE-1.1` + `DA3METRIC-LARGE`), and `gsplat`:

```bash
cd infra/gcp-3dgs
PROJECT_ID=<your-gcp-project> \
REGION=europe-west4 \
INSTALL_ML_BACKENDS=1 \
FRONTEND_ORIGIN=https://your-app.example.com \
./deploy.sh
```

Optional: populate cached model weights into the read-only weights bucket so Cloud Run Jobs mount them instantly at `/mnt/weights`:
- `gs://<prefix>-weights/anysplat/`
- `gs://<prefix>-weights/da3-large-1.1/`
- `gs://<prefix>-weights/da3metric-large/`

### Hackathon / Restricted IAM (Editor-role) Deployment

In shared hackathon GCP projects (such as `berlinhack26ber-4183`) where participant accounts do not have `resourcemanager.projects.setIamPolicy`, `iam.serviceAccounts.create`, or `serviceusage.services.enable`:

- **Service Account fallback**: `deploy.sh` first tries to create and bind `sitecheck-3dgs-worker@<project>.iam.gserviceaccount.com`. If SA creation or bucket IAM binding is denied, it automatically falls back to the default Compute Engine service account `${PROJECT_NUMBER}-compute@developer.gserviceaccount.com` (which already carries project-level GCS access).
- **Explicit override**: You can also skip custom SA creation directly by setting `WORKER_SA`:
  ```bash
  PROJECT_ID=berlinhack26ber-4183 \
  WORKER_SA="<project-number>-compute@developer.gserviceaccount.com" \
  ./deploy.sh
  ```
- **Pre-enabled APIs**: `deploy.sh` checks already-enabled APIs first and logs a non-fatal warning if `gcloud services enable` lacks `serviceusage.services.enable`, allowing deployment to proceed when APIs are pre-enabled by project admins.

### Alternative: Terraform

```bash
# Build the worker image first via Cloud Build
gcloud builds submit ./worker \
  --region=europe-west4 \
  --config=./worker/cloudbuild.yaml

cd terraform
terraform init
terraform apply -var="project_id=<your-gcp-project>" -var="region=europe-west4"
```

## 3. Smoke Test End-to-End

1. Upload a short sample `.mp4` tour video to the raw bucket:
   ```bash
   gcloud storage cp /path/to/sample_tour.mp4 \
     "gs://${PROJECT_ID}-sitecheck-3dgs-raw/audits/smoke-001/video.mp4"
   ```

2. Execute the Cloud Run Job with per-run overrides:
   ```bash
   gcloud run jobs execute sitecheck-3dgs-worker \
     --region=europe-west4 \
     --wait \
     --update-env-vars="JOB_ID=smoke-001,AUDIT_ID=smoke-001,ZONE_NAME=living-room,PIPELINE_PRESET=fast,BACKEND_ENGINE=auto,INPUT_VIDEO_GCS_URI=gs://${PROJECT_ID}-sitecheck-3dgs-raw/audits/smoke-001/video.mp4,OUTPUT_GCS_PREFIX=gs://${PROJECT_ID}-sitecheck-3dgs-scenes/audits/smoke-001/"
   ```

3. Verify outputs in the scenes bucket:
   ```bash
   gcloud storage ls -l "gs://${PROJECT_ID}-sitecheck-3dgs-scenes/audits/smoke-001/"
   gcloud storage cat "gs://${PROJECT_ID}-sitecheck-3dgs-scenes/audits/smoke-001/metadata.json"
   ```

Expected output files:
- `scene.spz`
- `thumbnail.jpg`
- `metadata.json`
