resource "google_storage_bucket" "rfp_files" {
  name                        = "${var.project_id}-${var.name_prefix}-files"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  versioning { enabled = true }
  encryption { default_kms_key_name = google_kms_crypto_key.storage.id }
  depends_on = [google_kms_crypto_key_iam_member.gcs]
}

resource "google_storage_bucket" "exports" {
  name                        = "${var.project_id}-${var.name_prefix}-exports"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  encryption { default_kms_key_name = google_kms_crypto_key.storage.id }
  depends_on = [google_kms_crypto_key_iam_member.gcs]
}
