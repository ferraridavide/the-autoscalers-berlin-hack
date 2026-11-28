output "project_id" {
  value = var.project_id
}

output "region" {
  value = var.region
}

output "raw_bucket" {
  value = google_storage_bucket.raw.name
}

output "scenes_bucket" {
  value = google_storage_bucket.scenes.name
}

output "weights_bucket" {
  value = google_storage_bucket.weights.name
}

output "artifact_registry_repo" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.worker_repo.repository_id}"
}

output "worker_service_account_email" {
  value = google_service_account.worker.email
}

output "cloud_run_job_name" {
  value = google_cloud_run_v2_job.worker.name
}

output "backend_env_snippet" {
  description = "Environment variables for the FastAPI backend."
  value       = <<-EOT
    GCP_PROJECT_ID=${var.project_id}
    GCP_REGION=${var.region}
    GCP_3DGS_RAW_BUCKET=${google_storage_bucket.raw.name}
    GCP_3DGS_SCENES_BUCKET=${google_storage_bucket.scenes.name}
    GCP_3DGS_WEIGHTS_BUCKET=${google_storage_bucket.weights.name}
    GCP_3DGS_JOB_NAME=${google_cloud_run_v2_job.worker.name}
  EOT
}
