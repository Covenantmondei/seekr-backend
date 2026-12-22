from unittest.mock import MagicMock, patch

import cloudinary.exceptions
import httpx
import pytest

from core.config import Settings
from core.exceptions import AppException
from core.storage import CloudinaryFileStorage


def _make_storage() -> CloudinaryFileStorage:
    return CloudinaryFileStorage(
        cloud_name="demo-cloud",
        api_key="key-123",
        api_secret="secret-456",
        folder="seekr",
        signed_url_ttl=120,
    )


def test_settings_require_cloudinary_credentials_outside_test() -> None:
    with pytest.raises(ValueError, match="CLOUDINARY_CLOUD_NAME"):
        Settings(
            _env_file=None,
            environment="dev",
            cloudinary_cloud_name="",
            cloudinary_api_key="k",
            cloudinary_api_secret="s",
        )


def test_save_document_uploads_authenticated_raw_asset() -> None:
    storage = _make_storage()
    with patch("core.storage.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {"public_id": "seekr/resumes/p1/r1.pdf"}
        asset = storage.save_document("resumes/p1/r1.pdf", b"%PDF-1.4", "application/pdf")

    assert asset.key == "seekr/resumes/p1/r1.pdf"
    assert asset.url is None
    kwargs = mock_upload.call_args.kwargs
    assert kwargs["public_id"] == "seekr/resumes/p1/r1.pdf"
    assert kwargs["resource_type"] == "raw"
    assert kwargs["type"] == "authenticated"
    assert kwargs["overwrite"] is False
    assert kwargs["cloud_name"] == "demo-cloud"


def test_save_public_image_returns_secure_url() -> None:
    storage = _make_storage()
    with patch("core.storage.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {
            "public_id": "seekr/logos/org1/abc",
            "secure_url": "https://res.cloudinary.com/demo-cloud/image/upload/seekr/logos/org1/abc.png",
        }
        asset = storage.save_public_image("logos/org1/abc", b"\x89PNG\r\n\x1a\n", "image/png")

    assert asset.key == "seekr/logos/org1/abc"
    assert asset.url is not None and asset.url.startswith("https://res.cloudinary.com/")
    kwargs = mock_upload.call_args.kwargs
    assert kwargs["resource_type"] == "image"
    assert kwargs["type"] == "upload"


def test_read_fetches_via_signed_url_and_handles_errors() -> None:
    storage = _make_storage()
    ok_resp = MagicMock(status_code=200, content=b"%PDF-1.4-bytes")

    with (
        patch("core.storage.cloudinary.utils.private_download_url") as mock_sign,
        patch("core.storage.httpx.get", return_value=ok_resp) as mock_get,
    ):
        mock_sign.return_value = "https://api.cloudinary.com/signed-url"
        data = storage.read("seekr/resumes/p1/r1.pdf")

    assert data == b"%PDF-1.4-bytes"
    assert mock_sign.call_args.kwargs["resource_type"] == "raw"
    assert mock_sign.call_args.kwargs["type"] == "authenticated"
    mock_get.assert_called_once()

    not_found_resp = MagicMock(status_code=404, content=b"")
    with (
        patch("core.storage.cloudinary.utils.private_download_url", return_value="https://x"),
        patch("core.storage.httpx.get", return_value=not_found_resp),
        pytest.raises(FileNotFoundError),
    ):
        storage.read("seekr/resumes/p1/missing.pdf")

    with (
        patch("core.storage.cloudinary.utils.private_download_url", return_value="https://x"),
        patch("core.storage.httpx.get", side_effect=httpx.ConnectError("down")),
        pytest.raises(AppException) as exc_info,
    ):
        storage.read("seekr/resumes/p1/r1.pdf")
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "STORAGE_ERROR"


def test_delete_uses_matching_resource_and_delivery_type() -> None:
    storage = _make_storage()
    with patch("core.storage.cloudinary.uploader.destroy") as mock_destroy:
        storage.delete("seekr/resumes/p1/r1.pdf", resource_type="raw")
        assert mock_destroy.call_args.kwargs["resource_type"] == "raw"
        assert mock_destroy.call_args.kwargs["type"] == "authenticated"

        storage.delete("seekr/logos/org1/abc", resource_type="image")
        assert mock_destroy.call_args.kwargs["resource_type"] == "image"
        assert mock_destroy.call_args.kwargs["type"] == "upload"

    with (
        patch(
            "core.storage.cloudinary.uploader.destroy",
            side_effect=cloudinary.exceptions.Error("boom"),
        ),
        pytest.raises(AppException) as exc_info,
    ):
        storage.delete("seekr/resumes/p1/r1.pdf")
    assert exc_info.value.status_code == 502
