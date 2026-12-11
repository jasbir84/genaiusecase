resource "google_cloud_tasks_queue" "jobs" {
  name       = "${var.name_prefix}-jobs"
  location   = var.region
  depends_on = [google_project_service.enabled]

  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 10
  }
  retry_config {
    max_attempts  = 5
    min_backoff   = "10s"
    max_backoff   = "300s"
    max_doublings = 4
  }
}
