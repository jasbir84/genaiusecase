output "api_url" { value = google_cloud_run_v2_service.api.uri }
output "worker_url" { value = google_cloud_run_v2_service.worker.uri }
output "image_repository" { value = google_artifact_registry_repository.images.repository_id }
output "files_bucket" { value = google_storage_bucket.rfp_files.name }
output "tasks_queue" { value = google_cloud_tasks_queue.jobs.name }
