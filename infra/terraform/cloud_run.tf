locals {
  image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}/backend:${var.image_tag}"

  common_env = {
    ENVIRONMENT        = "production"
    GCP_PROJECT_ID     = var.project_id
    GCP_REGION         = var.region
    GCS_RFP_BUCKET     = google_storage_bucket.rfp_files.name
    GCS_EXPORT_BUCKET  = google_storage_bucket.exports.name
    TASKS_QUEUE_NAME   = google_cloud_tasks_queue.jobs.name
    OIDC_ISSUER        = var.oidc_issuer
    OIDC_AUDIENCE      = var.oidc_audience
    LLM_PROVIDER       = "vertex"
    EMBEDDING_PROVIDER = "vertex"
    LLM_MODEL_ID       = var.llm_model_id
    EMBEDDING_MODEL_ID = var.embedding_model_id
    DB_HOST            = google_sql_database_instance.main.private_ip_address
    DB_NAME            = google_sql_database.app.name
  }
}

resource "google_cloud_run_v2_service" "api" {
  name                = "${var.name_prefix}-api"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL" # protect with IAP or Identity Platform tokens
  deletion_protection = false

  template {
    service_account = google_service_account.api.email
    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }
    containers {
      image = local.image
      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "DB_USER"
        value = "rfp_app"
      }
      env {
        name = "DB_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.app["db-app-password"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "WORKER_URL"
        value = google_cloud_run_v2_service.worker.uri
      }
    }
  }
  depends_on = [google_secret_manager_secret_version.app]
}

# The worker only accepts calls from the Cloud Tasks caller service account.
resource "google_cloud_run_v2_service" "worker" {
  name                = "${var.name_prefix}-worker"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account = google_service_account.worker.email
    timeout         = "900s"
    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }
    containers {
      image = local.image
      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "SERVICE_MODULE"
        value = "app.worker:app" # added by task 1.7
      }
      env {
        name  = "DB_USER"
        value = "rfp_app"
      }
      env {
        name = "DB_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.app["db-app-password"].secret_id
            version = "latest"
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_version.app]
}

resource "google_cloud_run_v2_service_iam_member" "worker_invoker" {
  name     = google_cloud_run_v2_service.worker.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.tasks.email}"
}

# Applies the SQL migrations with the owner role and sets the rfp_app password.
resource "google_cloud_run_v2_job" "migrate" {
  name                = "${var.name_prefix}-migrate"
  location            = var.region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.migrator.email
      vpc_access {
        connector = google_vpc_access_connector.main.id
        egress    = "PRIVATE_RANGES_ONLY"
      }
      containers {
        image   = local.image
        command = ["python", "-m", "app.infrastructure.migrate"]
        env {
          name  = "DATABASE_URL"
          value = "postgresql://rfp_migrator@${google_sql_database_instance.main.private_ip_address}:5432/${google_sql_database.app.name}"
        }
        env {
          name = "PGPASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app["db-migrator-password"].secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "APP_DB_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app["db-app-password"].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_version.app]
}
