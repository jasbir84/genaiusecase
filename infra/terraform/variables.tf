variable "project_id" {
  description = "Google Cloud project ID. Placeholder until the user chooses one."
  type        = string
  default     = "REPLACE_WITH_GCP_PROJECT_ID"
}

variable "region" {
  description = "Region for Cloud Run, Cloud SQL, KMS, Storage and Cloud Tasks."
  type        = string
  default     = "REPLACE_WITH_GCP_REGION"
}

variable "name_prefix" {
  description = "Prefix for resource names."
  type        = string
  default     = "rfp"
}

variable "image_tag" {
  description = "Container image tag deployed to Cloud Run (set by Cloud Build)."
  type        = string
  default     = "latest"
}

variable "oidc_issuer" {
  description = "OIDC issuer URL of the identity provider (Identity Platform or IAP federation)."
  type        = string
  default     = "REPLACE_WITH_OIDC_ISSUER_URL"
}

variable "oidc_audience" {
  description = "Expected audience of bearer tokens."
  type        = string
  default     = "REPLACE_WITH_OIDC_AUDIENCE"
}

variable "llm_model_id" {
  type    = string
  default = "gemini-2.5-flash"
}

variable "embedding_model_id" {
  type    = string
  default = "text-embedding-005"
}

variable "db_tier" {
  type    = string
  default = "db-custom-2-7680"
}

variable "repo_owner" {
  description = "GitHub owner for the Cloud Build trigger. Leave empty to skip the trigger."
  type        = string
  default     = ""
}

variable "repo_name" {
  type    = string
  default = ""
}
