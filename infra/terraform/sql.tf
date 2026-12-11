resource "random_password" "db_migrator" {
  length  = 32
  special = false
}

resource "random_password" "db_app" {
  length  = 32
  special = false
}

resource "google_sql_database_instance" "main" {
  name                = "${var.name_prefix}-pg"
  region              = var.region
  database_version    = "POSTGRES_16"
  encryption_key_name = google_kms_crypto_key.database.id
  deletion_protection = true

  settings {
    tier              = var.db_tier
    availability_type = "REGIONAL"
    disk_autoresize   = true

    ip_configuration {
      ipv4_enabled    = false # private IP only
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }
    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }
    database_flags {
      name  = "cloudsql.enable_pgaudit"
      value = "on"
    }
  }

  depends_on = [
    google_service_networking_connection.private_services,
    google_kms_crypto_key_iam_member.sql,
  ]
}

resource "google_sql_database" "app" {
  name     = "rfp"
  instance = google_sql_database_instance.main.name
}

# Only the migration (owner) user is created here. Cloud SQL users created through the API join
# cloudsqlsuperuser, which would bypass the audit_log grants, so the least-privilege rfp_app role is
# created by migration 0004 and its password is set by the migration job from Secret Manager.
resource "google_sql_user" "migrator" {
  name     = "rfp_migrator"
  instance = google_sql_database_instance.main.name
  password = random_password.db_migrator.result
}
