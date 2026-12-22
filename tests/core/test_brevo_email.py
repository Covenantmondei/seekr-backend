from unittest.mock import MagicMock, patch

import httpx
import pytest

from core.config import Settings
from core.email import (
    BREVO_SEND_EMAIL_URL,
    BrevoEmailSender,
    EmailMessage,
    build_organisation_invitation_email,
    build_password_reset_email,
)
from core.exceptions import AppException


def _make_sender() -> BrevoEmailSender:
    return BrevoEmailSender(
        api_key="xkeysib-test-secret",
        sender_email="noreply@seekr.example.com",
        sender_name="Seekr",
        timeout_seconds=10.0,
    )


def test_settings_require_brevo_credentials_outside_test() -> None:
    with pytest.raises(ValueError, match="BREVO_API_KEY"):
        Settings(
            _env_file=None,
            environment="dev",
            cloudinary_cloud_name="c",
            cloudinary_api_key="k",
            cloudinary_api_secret="s",
            brevo_api_key="",
            brevo_sender_email="noreply@seekr.example.com",
        )

    with pytest.raises(ValueError, match="BREVO_SENDER_EMAIL"):
        Settings(
            _env_file=None,
            environment="dev",
            cloudinary_cloud_name="c",
            cloudinary_api_key="k",
            cloudinary_api_secret="s",
            brevo_api_key="xkeysib-test",
            brevo_sender_email="",
        )


def test_brevo_send_posts_expected_payload_and_headers() -> None:
    sender = _make_sender()
    ok_response = MagicMock(status_code=201)
    ok_response.json.return_value = {"messageId": "<msg-123>"}

    msg = EmailMessage(
        to="ada@example.com",
        subject="Hello",
        body="Plain text body",
        html_body="<p>HTML body</p>",
    )
    with patch("core.email.httpx.post", return_value=ok_response) as mock_post:
        sender.send(msg)

    mock_post.assert_called_once()
    assert mock_post.call_args.args[0] == BREVO_SEND_EMAIL_URL
    kwargs = mock_post.call_args.kwargs
    assert kwargs["headers"]["api-key"] == "xkeysib-test-secret"
    assert kwargs["timeout"] == 10.0
    assert kwargs["json"] == {
        "sender": {"email": "noreply@seekr.example.com", "name": "Seekr"},
        "to": [{"email": "ada@example.com"}],
        "subject": "Hello",
        "textContent": "Plain text body",
        "htmlContent": "<p>HTML body</p>",
    }


def test_brevo_send_omits_html_content_when_none() -> None:
    sender = _make_sender()
    ok_response = MagicMock(status_code=201)
    ok_response.json.return_value = {"messageId": "<msg-456>"}

    msg = EmailMessage(to="ada@example.com", subject="Plain", body="Only text")
    with patch("core.email.httpx.post", return_value=ok_response) as mock_post:
        sender.send(msg)

    assert "htmlContent" not in mock_post.call_args.kwargs["json"]


def test_brevo_send_maps_errors_to_502_without_leaking_key() -> None:
    sender = _make_sender()
    msg = EmailMessage(to="ada@example.com", subject="Hello", body="Body")

    error_response = MagicMock(status_code=401)
    with (
        patch("core.email.httpx.post", return_value=error_response),
        pytest.raises(AppException) as exc_info,
    ):
        sender.send(msg)
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "EMAIL_DELIVERY_ERROR"
    assert "xkeysib-test-secret" not in exc_info.value.message

    with (
        patch("core.email.httpx.post", side_effect=httpx.ConnectError("network down")),
        pytest.raises(AppException) as exc_info,
    ):
        sender.send(msg)
    assert exc_info.value.status_code == 502
    assert exc_info.value.code == "EMAIL_DELIVERY_ERROR"


def test_email_templates_escape_html() -> None:
    reset = build_password_reset_email(
        to="ada@example.com",
        full_name="<script>alert(1)</script>",
        otp="482910",
        expires_minutes=10,
    )
    assert reset.html_body is not None
    assert "<script>" not in reset.html_body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in reset.html_body
    assert "482910" in reset.html_body

    invite = build_organisation_invitation_email(
        to="new@acme.com",
        organisation_name="Acme <Inc>",
        role="recruiter",
        token="tok123",
        expires_days=7,
        frontend_url="https://app.seekr.example.com",
    )
    assert invite.html_body is not None
    assert "Acme &lt;Inc&gt;" in invite.html_body
    assert "https://app.seekr.example.com/invitations/accept?token=tok123" in invite.html_body
