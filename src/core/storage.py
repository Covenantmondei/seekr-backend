import io
import time
from dataclasses import dataclass
from typing import Literal, Protocol

import cloudinary.api
import cloudinary.exceptions
import cloudinary.uploader
import cloudinary.utils
import httpx

from core.config import get_settings
from core.exceptions import AppException, BadRequestError

ResourceType = Literal["raw", "image"]


@dataclass(frozen=True)
class StoredAsset:
    key: str
    url: str | None = None


class FileStorage(Protocol):
    def save_document(self, key: str, data: bytes, content_type: str) -> StoredAsset: ...

    def save_public_image(self, key: str, data: bytes, content_type: str) -> StoredAsset: ...

    def read(self, key: str) -> bytes: ...

    def delete(self, key: str, *, resource_type: ResourceType = "raw") -> None: ...

    def exists(self, key: str) -> bool: ...


class CloudinaryFileStorage:
    """Cloudinary storage backend.

    Documents (CVs) are stored as authenticated raw assets so they cannot be
    accessed without a short-lived signed URL fetched by the backend.
    Images (organisation logos) are stored as public upload assets.
    """

    def __init__(
        self,
        *,
        cloud_name: str,
        api_key: str,
        api_secret: str,
        folder: str = "seekr",
        signed_url_ttl: int = 300,
    ) -> None:
        self.cloud_name = cloud_name
        self.api_key = api_key
        self.api_secret = api_secret
        self.folder = folder.strip("/")
        self.signed_url_ttl = signed_url_ttl

    @property
    def _auth_kwargs(self) -> dict[str, str]:
        return {
            "cloud_name": self.cloud_name,
            "api_key": self.api_key,
            "api_secret": self.api_secret,
        }

    def _public_id(self, key: str) -> str:
        clean_key = key.strip("/")
        if not clean_key or "\\" in clean_key or ".." in clean_key.split("/"):
            raise ValueError("Invalid storage key.")
        return f"{self.folder}/{clean_key}" if self.folder else clean_key

    def save_document(self, key: str, data: bytes, content_type: str) -> StoredAsset:
        del content_type  # Cloudinary identifies raw files by extension/content.
        public_id = self._public_id(key)
        try:
            result = cloudinary.uploader.upload(
                io.BytesIO(data),
                public_id=public_id,
                resource_type="raw",
                type="authenticated",
                overwrite=False,
                unique_filename=False,
                **self._auth_kwargs,
            )
        except cloudinary.exceptions.Error as exc:
            raise AppException(
                "Failed to upload document to storage.",
                code="STORAGE_ERROR",
                status_code=502,
            ) from exc
        return StoredAsset(key=str(result["public_id"]), url=None)

    def save_public_image(self, key: str, data: bytes, content_type: str) -> StoredAsset:
        del content_type
        public_id = self._public_id(key)
        try:
            result = cloudinary.uploader.upload(
                io.BytesIO(data),
                public_id=public_id,
                resource_type="image",
                type="upload",
                overwrite=True,
                unique_filename=False,
                **self._auth_kwargs,
            )
        except cloudinary.exceptions.Error as exc:
            raise AppException(
                "Failed to upload image to storage.",
                code="STORAGE_ERROR",
                status_code=502,
            ) from exc
        return StoredAsset(key=str(result["public_id"]), url=str(result["secure_url"]))

    def read(self, key: str) -> bytes:
        expires_at = int(time.time()) + self.signed_url_ttl
        try:
            signed_url = cloudinary.utils.private_download_url(
                key,
                "",
                resource_type="raw",
                type="authenticated",
                expires_at=expires_at,
                **self._auth_kwargs,
            )
            response = httpx.get(signed_url, timeout=30.0, follow_redirects=True)
        except (cloudinary.exceptions.Error, httpx.HTTPError) as exc:
            raise AppException(
                "Failed to download document from storage.",
                code="STORAGE_ERROR",
                status_code=502,
            ) from exc

        if response.status_code == 404:
            raise FileNotFoundError(f"Stored file not found: {key}")
        if response.status_code >= 400:
            raise AppException(
                "Failed to download document from storage.",
                code="STORAGE_ERROR",
                status_code=502,
            )
        return response.content

    def delete(self, key: str, *, resource_type: ResourceType = "raw") -> None:
        delivery_type = "authenticated" if resource_type == "raw" else "upload"
        try:
            cloudinary.uploader.destroy(
                key,
                resource_type=resource_type,
                type=delivery_type,
                invalidate=True,
                **self._auth_kwargs,
            )
        except cloudinary.exceptions.Error as exc:
            raise AppException(
                "Failed to delete file from storage.",
                code="STORAGE_ERROR",
                status_code=502,
            ) from exc

    def exists(self, key: str) -> bool:
        try:
            cloudinary.api.resource(
                key,
                resource_type="raw",
                type="authenticated",
                **self._auth_kwargs,
            )
            return True
        except cloudinary.exceptions.NotFound:
            return False
        except cloudinary.exceptions.Error as exc:
            raise AppException(
                "Failed to inspect storage object.",
                code="STORAGE_ERROR",
                status_code=502,
            ) from exc


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"


def validate_image_file(data: bytes, *, max_size_bytes: int, max_size_mb: int) -> str:
    """Validate image size and magic bytes. Returns content_type."""
    if not data:
        raise BadRequestError("Uploaded image file is empty.", code="EMPTY_FILE")
    if len(data) > max_size_bytes:
        raise AppException(
            f"Image file exceeds the maximum allowed size of {max_size_mb} MB.",
            code="FILE_TOO_LARGE",
            status_code=413,
        )
    if data.startswith(PNG_MAGIC):
        return "image/png"
    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise BadRequestError(
        "Unsupported image file type. Only PNG, JPEG, and WebP images are allowed.",
        code="INVALID_FILE_TYPE",
    )


def get_file_storage() -> FileStorage:
    settings = get_settings()
    return CloudinaryFileStorage(
        cloud_name=settings.cloudinary_cloud_name,
        api_key=settings.cloudinary_api_key,
        api_secret=settings.cloudinary_api_secret,
        folder=settings.cloudinary_folder,
        signed_url_ttl=settings.cloudinary_signed_url_ttl,
    )
