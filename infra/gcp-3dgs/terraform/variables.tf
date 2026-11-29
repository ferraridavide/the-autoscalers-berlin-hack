variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "GCP region supporting Cloud Run Jobs with NVIDIA L4 GPUs."
  type        = string
  default     = "europe-west4"
}

variable "bucket_prefix" {
  description = "Prefix for raw, scenes, and weights GCS buckets. Defaults to <project_id>-sitecheck-3dgs."
  type        = string
  default     = ""
}

variable "frontend_origins" {
  description = "Additional frontend origins allowed in GCS CORS rules (http://localhost:5173 is always included)."
  type        = list(string)
  default     = []
}

variable "artifact_repo_name" {
  description = "Artifact Registry Docker repository name."
  type        = string
  default     = "sitecheck-3dgs"
}

variable "image_tag" {
  description = "Immutable container image tag (e.g. git SHA or release tag) for sitecheck-3dgs-worker. Mutable 'latest' is disallowed."
  type        = string
  default     = ""

  validation {
    condition     = var.image_tag != "latest"
    error_message = "image_tag must not be mutable 'latest'; supply an immutable commit SHA, release tag, or full digest via worker_image."
  }
}

variable "worker_image" {
  description = "Optional full container image URI override (prefer an immutable @sha256:... digest)."
  type        = string
  default     = ""

  validation {
    condition     = var.worker_image == "" || !endswith(var.worker_image, ":latest")
    error_message = "worker_image must not end with mutable ':latest'; use an immutable tag or @sha256:... digest."
  }
}

variable "job_name" {
  description = "Cloud Run Job name."
  type        = string
  default     = "sitecheck-3dgs-worker"
}

variable "service_account_name" {
  description = "Runtime service account ID for the Cloud Run Job."
  type        = string
  default     = "sitecheck-3dgs-worker"
}

variable "default_pipeline_preset" {
  description = "Default 3DGS reconstruction preset (fast or quality)."
  type        = string
  default     = "fast"
}

variable "force_destroy_buckets" {
  description = "Allow Terraform to destroy non-empty GCS buckets (useful for hackathon teardown)."
  type        = bool
  default     = false
}
