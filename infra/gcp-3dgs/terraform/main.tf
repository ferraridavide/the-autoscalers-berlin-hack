terraform {
  required_version = ">= 1.5.0"

  # Production deployments should use a remote GCS state backend with locking.
  # Uncomment and initialize with:
  #   terraform init -backend-config="bucket=<tf-state-bucket>" -backend-config="prefix=sitecheck-3dgs"
  # backend "gcs" {}

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  bucket_prefix  = var.bucket_prefix != "" ? var.bucket_prefix : "${var.project_id}-sitecheck-3dgs"
  raw_bucket     = "${local.bucket_prefix}-raw"
  scenes_bucket  = "${local.bucket_prefix}-scenes"
  weights_bucket = "${local.bucket_prefix}-weights"
  cors_origins   = distinct(concat(["http://localhost:5173"], var.frontend_origins))
  worker_image   = var.worker_image != "" ? var.worker_image : "${var.region}-docker.pkg.dev/${var.project_id}/${var.artifact_repo_name}/sitecheck-3dgs-worker:${var.image_tag}"

  required_apis = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "storage.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
  ])
}

resource "google_project_service" "apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "worker_repo" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_repo_name
  description   = "Remote Site Check 3D Gaussian Splatting worker images"
  format        = "DOCKER"

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "raw" {
  name                        = local.raw_bucket
  project                     = var.project_id
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.force_destroy_buckets

  lifecycle_rule {
    condition {
      age = 3
    }
    action {
      type = "Delete"
    }
  }

  cors {
    origin          = local.cors_origins
    method          = ["PUT", "GET", "HEAD", "OPTIONS"]
    response_header = ["Content-Type", "Content-Length", "ETag", "x-goog-resumable"]
    max_age_seconds = 3600
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "scenes" {
  name                        = local.scenes_bucket
  project                     = var.project_id
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.force_destroy_buckets

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      num_newer_versions = 3
      days_since_noncurrent_time = 30
    }
    action {
      type = "Delete"
    }
  }

  cors {
    origin          = local.cors_origins
    method          = ["GET", "HEAD", "OPTIONS"]
    response_header = ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag"]
    max_age_seconds = 3600
  }

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "weights" {
  name                        = local.weights_bucket
  project                     = var.project_id
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.force_destroy_buckets

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "worker" {
  account_id   = var.service_account_name
  display_name = "SiteCheck 3DGS Cloud Run Job Worker"
  project      = var.project_id

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "worker_raw_viewer" {
  bucket = google_storage_bucket.raw.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_storage_bucket_iam_member" "worker_scenes_user" {
  bucket = google_storage_bucket.scenes.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_storage_bucket_iam_member" "worker_weights_viewer" {
  bucket = google_storage_bucket.weights.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_cloud_run_v2_job" "worker" {
  name     = var.job_name
  project  = var.project_id
  location = var.region

  template {
    template {
      service_account               = google_service_account.worker.email
      timeout                       = "3600s"
      max_retries                   = 1
      gpu_zonal_redundancy_disabled = true

      node_selector {
        accelerator = "nvidia-l4"
      }

      volumes {
        name = "weights"
        gcs {
          bucket    = google_storage_bucket.weights.name
          read_only = true
        }
      }

      containers {
        image = local.worker_image

        resources {
          limits = {
            cpu              = "4"
            memory           = "16Gi"
            "nvidia.com/gpu" = "1"
          }
        }

        env {
          name  = "WEIGHTS_DIR"
          value = "/mnt/weights"
        }

        env {
          name  = "PIPELINE_PRESET"
          value = var.default_pipeline_preset
        }

        env {
          name  = "BACKEND_ENGINE"
          value = "auto"
        }

        volume_mounts {
          name       = "weights"
          mount_path = "/mnt/weights"
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition     = var.worker_image != "" || var.image_tag != ""
      error_message = "Set either worker_image (preferred: @sha256:... digest) or an immutable image_tag."
    }
  }

  depends_on = [
    google_project_service.apis,
    google_artifact_registry_repository.worker_repo,
    google_storage_bucket_iam_member.worker_raw_viewer,
    google_storage_bucket_iam_member.worker_scenes_user,
    google_storage_bucket_iam_member.worker_weights_viewer,
  ]
}
