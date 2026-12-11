# Trigger runs /cloudbuild.yaml on pushes to main. Created only when repo_owner is set, and it
# needs the Cloud Build GitHub app connected to the project.
resource "google_cloudbuild_trigger" "main" {
  count           = var.repo_owner == "" ? 0 : 1
  name            = "${var.name_prefix}-main"
  location        = "global"
  filename        = "cloudbuild.yaml"
  service_account = google_service_account.build.id

  github {
    owner = var.repo_owner
    name  = var.repo_name
    push { branch = "^main$" }
  }

  substitutions = {
    _REGION = var.region
    _REPO   = google_artifact_registry_repository.images.repository_id
    _PREFIX = var.name_prefix
  }
}
