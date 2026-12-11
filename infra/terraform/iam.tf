resource "google_service_account" "api" {
  account_id   = "${var.name_prefix}-api"
  display_name = "RFP API (Cloud Run)"
}

resource "google_service_account" "worker" {
  account_id   = "${var.name_prefix}-worker"
  display_name = "RFP worker (Cloud Run)"
}

resource "google_service_account" "migrator" {
  account_id   = "${var.name_prefix}-migrator"
  display_name = "RFP database migration job"
}

resource "google_service_account" "tasks" {
  account_id   = "${var.name_prefix}-tasks"
  display_name = "Cloud Tasks caller for the worker"
}

resource "google_service_account" "build" {
  account_id   = "${var.name_prefix}-build"
  display_name = "Cloud Build"
}

locals {
  runtime_sas = {
    api    = google_service_account.api.email
    worker = google_service_account.worker.email
  }
}

# Vertex AI, Cloud SQL client, logs and metrics for both runtime services.
resource "google_project_iam_member" "runtime" {
  for_each = {
    for pair in setproduct(keys(local.runtime_sas), [
      "roles/aiplatform.user",
      "roles/cloudsql.client",
      "roles/logging.logWriter",
      "roles/monitoring.metricWriter",
    ]) : "${pair[0]}-${pair[1]}" => { sa = local.runtime_sas[pair[0]], role = pair[1] }
  }
  project = var.project_id
  role    = each.value.role
  member  = "serviceAccount:${each.value.sa}"
}

resource "google_project_iam_member" "worker_documentai" {
  project = var.project_id
  role    = "roles/documentai.apiUser"
  member  = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_project_iam_member" "migrator_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.migrator.email}"
}

# Storage buckets: API and worker read and write objects. KMS access goes through the bucket key.
resource "google_storage_bucket_iam_member" "files" {
  for_each = local.runtime_sas
  bucket   = google_storage_bucket.rfp_files.name
  role     = "roles/storage.objectUser"
  member   = "serviceAccount:${each.value}"
}

resource "google_storage_bucket_iam_member" "exports" {
  for_each = local.runtime_sas
  bucket   = google_storage_bucket.exports.name
  role     = "roles/storage.objectUser"
  member   = "serviceAccount:${each.value}"
}

# API enqueues Cloud Tasks and may act as the task caller identity.
resource "google_project_iam_member" "api_enqueuer" {
  project = var.project_id
  role    = "roles/cloudtasks.enqueuer"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_service_account_iam_member" "api_acts_as_tasks" {
  service_account_id = google_service_account.tasks.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.api.email}"
}

# Secret access, one secret per service account.
resource "google_secret_manager_secret_iam_member" "app_password" {
  for_each  = local.runtime_sas
  secret_id = google_secret_manager_secret.app["db-app-password"].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${each.value}"
}

resource "google_secret_manager_secret_iam_member" "migrator_secrets" {
  for_each  = google_secret_manager_secret.app
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.migrator.email}"
}

# Cloud Build: push images, deploy Cloud Run, run the migration job, write logs.
resource "google_project_iam_member" "build" {
  for_each = toset([
    "roles/run.developer",
    "roles/logging.logWriter",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.build.email}"
}

resource "google_artifact_registry_repository_iam_member" "build_push" {
  repository = google_artifact_registry_repository.images.name
  location   = var.region
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.build.email}"
}

resource "google_service_account_iam_member" "build_acts_as_runtime" {
  for_each = {
    api      = google_service_account.api.name
    worker   = google_service_account.worker.name
    migrator = google_service_account.migrator.name
  }
  service_account_id = each.value
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.build.email}"
}
