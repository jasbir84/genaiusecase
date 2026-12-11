locals {
  secrets = {
    db-migrator-password = random_password.db_migrator.result
    db-app-password      = random_password.db_app.result
  }
}

# The generated passwords are also in Terraform state. Keep the state bucket private and encrypted.
resource "google_secret_manager_secret" "app" {
  for_each  = local.secrets
  secret_id = "${var.name_prefix}-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.enabled]
}

resource "google_secret_manager_secret_version" "app" {
  for_each    = local.secrets
  secret      = google_secret_manager_secret.app[each.key].id
  secret_data = each.value
}
