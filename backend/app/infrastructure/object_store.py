"""Object storage for original files and exports (Req 12.6).

``GcsObjectStore`` writes to a Cloud Storage bucket. The buckets use a customer-managed Cloud KMS
key as their default encryption (see infra/terraform/storage.tf); ``kms_key_name`` additionally
pins the key on each write. ``InMemoryObjectStore`` is the test fake.
"""
from typing import Protocol

from app.config import ConfigurationError, Settings


class ObjectNotFound(Exception):
    pass


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...
    def get(self, key: str) -> bytes: ...


class InMemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.objects[key] = bytes(data)

    def get(self, key: str) -> bytes:
        try:
            return self.objects[key]
        except KeyError:
            raise ObjectNotFound(key) from None


class GcsObjectStore:
    """Needs the ``gcp`` extra. Untested against a real bucket: no Google Cloud call is made in tests."""

    def __init__(self, bucket: str, kms_key_name: str | None = None, client=None) -> None:
        if client is None:
            from google.cloud import storage

            client = storage.Client()
        self._bucket = client.bucket(bucket)
        self._kms_key_name = kms_key_name or None

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        blob = self._bucket.blob(key, kms_key_name=self._kms_key_name)
        blob.upload_from_string(data, content_type=content_type)

    def get(self, key: str) -> bytes:
        blob = self._bucket.blob(key)
        if not blob.exists():
            raise ObjectNotFound(key)
        return blob.download_as_bytes()


def build_object_store(settings: Settings) -> ObjectStore:
    if settings.gcs_rfp_bucket.startswith("REPLACE_WITH"):
        raise ConfigurationError("Set GCS_RFP_BUCKET before storing files.")
    return GcsObjectStore(settings.gcs_rfp_bucket, settings.gcs_kms_key_name)


def build_export_object_store(settings: Settings) -> ObjectStore:
    if settings.gcs_export_bucket.startswith("REPLACE_WITH"):
        raise ConfigurationError("Set GCS_EXPORT_BUCKET before exporting files.")
    return GcsObjectStore(settings.gcs_export_bucket, settings.gcs_kms_key_name)
