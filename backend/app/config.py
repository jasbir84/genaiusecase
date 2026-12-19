"""Configuration loading. All values come from environment variables or a local .env file.

The Google Cloud project, region and identity provider are not decided yet, so they
default to obvious placeholders. ``Settings.require_gcp()`` refuses to run real Google
Cloud adapters while a placeholder is still in place.
"""

from functools import lru_cache
from typing import Literal
from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_PROJECT = "REPLACE_WITH_GCP_PROJECT_ID"
PLACEHOLDER_REGION = "REPLACE_WITH_GCP_REGION"
PLACEHOLDER_OIDC_ISSUER = "REPLACE_WITH_OIDC_ISSUER_URL"
PLACEHOLDER_OIDC_AUDIENCE = "REPLACE_WITH_OIDC_AUDIENCE"


class ConfigurationError(RuntimeError):
    """Raised when a setting needed for the requested mode is missing or still a placeholder."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "test", "staging", "production"] = "local"
    # Either set DATABASE_URL, or DB_HOST, DB_NAME, DB_USER and DB_PASSWORD (Cloud Run + Secret Manager).
    database_url_override: str | None = Field(default=None, validation_alias="DATABASE_URL")
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "rfp"
    db_user: str = "rfp_app"
    db_password: str = ""

    # Google Cloud
    gcp_project_id: str = PLACEHOLDER_PROJECT
    gcp_region: str = PLACEHOLDER_REGION
    gcs_rfp_bucket: str = "REPLACE_WITH_RFP_BUCKET"
    gcs_export_bucket: str = "REPLACE_WITH_EXPORT_BUCKET"
    gcs_kms_key_name: str | None = None  # optional: pin the Cloud KMS key on each write
    docai_location: str = "eu"  # Document AI multi-region ("eu" or "us")
    docai_layout_processor_id: str = "REPLACE_WITH_DOCAI_LAYOUT_PROCESSOR_ID"
    docai_ocr_processor_id: str = "REPLACE_WITH_DOCAI_OCR_PROCESSOR_ID"
    libreoffice_binary: str = "soffice"  # headless LibreOffice, used for PDF export
    tasks_queue_name: str = "rfp-jobs"
    worker_url: str = "http://localhost:8081"
    tasks_service_account_email: str = "REPLACE_WITH_TASKS_SERVICE_ACCOUNT_EMAIL"

    # Identity (IAP or Identity Platform, federated to the organisation's provider)
    oidc_issuer: str = PLACEHOLDER_OIDC_ISSUER
    oidc_audience: str = PLACEHOLDER_OIDC_AUDIENCE

    # Providers: "fake" runs offline, "vertex" calls Vertex AI.
    llm_provider: Literal["fake", "vertex"] = "fake"
    embedding_provider: Literal["fake", "vertex"] = "fake"
    llm_model_id: str = "gemini-2.5-flash"
    embedding_model_id: str = "text-embedding-005"
    embedding_dimensions: int = Field(default=768, gt=0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    provider_max_attempts: int = Field(default=3, ge=1)
    provider_backoff_base_seconds: float = Field(default=1.0, ge=0)

    # Browser origins allowed to call the API cross-origin, comma separated (CORS_ALLOWED_ORIGINS).
    # Empty (default) means same-origin only: no CORS headers are sent.
    cors_allowed_origins: str = ""
    # Retrieval and confidence thresholds (design.md: configurable)
    relevance_threshold: float = 0.0
    high_score: float = 0.75
    medium_score: float = 0.5

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in self.cors_allowed_origins.split(",") if o.strip()]
        if "*" in origins:
            raise ConfigurationError("CORS_ALLOWED_ORIGINS must list explicit origins, not *.")
        return origins

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        auth = quote(self.db_user, safe="")
        if self.db_password:
            auth += ":" + quote(self.db_password, safe="")
        return f"postgresql://{auth}@{self.db_host}:{self.db_port}/{self.db_name}"

    def require_gcp(self) -> None:
        missing = [
            name
            for name, value, placeholder in (
                ("GCP_PROJECT_ID", self.gcp_project_id, PLACEHOLDER_PROJECT),
                ("GCP_REGION", self.gcp_region, PLACEHOLDER_REGION),
            )
            if not value or value == placeholder
        ]
        if missing:
            raise ConfigurationError(
                "Set " + ", ".join(missing) + " before using Google Cloud adapters."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
