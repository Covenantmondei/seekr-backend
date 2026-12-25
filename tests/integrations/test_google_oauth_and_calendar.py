import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from core import config
from core.crypto import decrypt_secret, encrypt_secret
from core.database import utcnow
from core.exceptions import BadRequestError, UnauthorizedError
from integrations import google_calendar, google_oauth
from integrations.models import GoogleConnection


def _configure_google(monkeypatch) -> str:
    fernet_key = Fernet.generate_key().decode("utf-8")
    settings = config.get_settings()
    monkeypatch.setattr(settings, "google_client_id", "client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret")
    monkeypatch.setattr(
        settings,
        "google_redirect_uri",
        "http://127.0.0.1:8000/api/integrations/google/callback",
    )
    monkeypatch.setattr(settings, "token_encryption_key", fernet_key)
    return fernet_key


def test_fernet_encryption_roundtrip_and_wrong_key() -> None:
    key1 = Fernet.generate_key().decode("utf-8")
    key2 = Fernet.generate_key().decode("utf-8")

    cipher = encrypt_secret("super-secret-refresh-token", key=key1)
    assert cipher != "super-secret-refresh-token"
    assert decrypt_secret(cipher, key=key1) == "super-secret-refresh-token"

    with pytest.raises(BadRequestError):
        decrypt_secret(cipher, key=key2)


def test_oauth_state_roundtrip_and_tamper_rejected(monkeypatch) -> None:
    _configure_google(monkeypatch)
    user_id = uuid.uuid4()
    state = google_oauth.create_oauth_state(user_id)
    assert google_oauth.verify_oauth_state(state) == user_id

    with pytest.raises(UnauthorizedError):
        google_oauth.verify_oauth_state(state + "tampered")


def test_oauth_callback_encrypts_tokens_and_preserves_refresh_token(
    test_db_session: Session,
    monkeypatch,
) -> None:
    _configure_google(monkeypatch)
    user = User(email="rec@google.com", password_hash="x", full_name="Rec User")
    test_db_session.add(user)
    test_db_session.commit()

    state = google_oauth.create_oauth_state(user.id)

    mock_flow = MagicMock()
    mock_flow.credentials = MagicMock(
        token="access-1",
        refresh_token="refresh-1",
        expiry=utcnow() + timedelta(hours=1),
        scopes=google_oauth.GOOGLE_SCOPES,
    )
    with (
        patch("integrations.google_oauth._build_flow", return_value=mock_flow),
        patch("integrations.google_oauth._fetch_google_email", return_value="Rec@Gmail.com"),
    ):
        status = google_oauth.handle_oauth_callback(test_db_session, code="auth-code", state=state)

    assert status.connected is True
    assert status.google_email == "rec@gmail.com"
    row = test_db_session.scalar(
        select(GoogleConnection).where(GoogleConnection.user_id == user.id)
    )
    assert row is not None
    assert row.encrypted_access_token != "access-1"
    assert decrypt_secret(row.encrypted_access_token) == "access-1"
    assert row.encrypted_refresh_token is not None
    assert decrypt_secret(row.encrypted_refresh_token) == "refresh-1"

    # Reconnect without refresh_token keeps the stored refresh_token intact.
    mock_flow.credentials = MagicMock(
        token="access-2",
        refresh_token=None,
        expiry=utcnow() + timedelta(hours=1),
        scopes=google_oauth.GOOGLE_SCOPES,
    )
    with (
        patch("integrations.google_oauth._build_flow", return_value=mock_flow),
        patch("integrations.google_oauth._fetch_google_email", return_value="rec@gmail.com"),
    ):
        google_oauth.handle_oauth_callback(test_db_session, code="auth-code-2", state=state)

    test_db_session.refresh(row)
    assert decrypt_secret(row.encrypted_access_token) == "access-2"
    assert row.encrypted_refresh_token is not None
    assert decrypt_secret(row.encrypted_refresh_token) == "refresh-1"


def test_expired_credentials_auto_refresh(test_db_session: Session, monkeypatch) -> None:
    _configure_google(monkeypatch)
    user = User(email="refresh@google.com", password_hash="x", full_name="Refresh User")
    test_db_session.add(user)
    test_db_session.flush()
    test_db_session.add(
        GoogleConnection(
            user_id=user.id,
            google_email="refresh@gmail.com",
            encrypted_access_token=encrypt_secret("old-access"),
            encrypted_refresh_token=encrypt_secret("stored-refresh"),
            token_expires_at=utcnow() - timedelta(minutes=5),
            scopes=" ".join(google_oauth.GOOGLE_SCOPES),
            calendar_id="primary",
        )
    )
    test_db_session.commit()

    def _fake_refresh(self, _request):
        self.token = "new-access"
        self.expiry = utcnow() + timedelta(hours=1)

    with patch("integrations.google_oauth.Credentials.refresh", _fake_refresh):
        creds, calendar_id = google_oauth.get_valid_credentials(test_db_session, user.id) or (
            None,
            "",
        )

    assert creds is not None
    assert creds.token == "new-access"
    assert calendar_id == "primary"
    row = test_db_session.scalar(
        select(GoogleConnection).where(GoogleConnection.user_id == user.id)
    )
    assert row is not None
    assert decrypt_secret(row.encrypted_access_token) == "new-access"


def test_google_calendar_create_update_delete_calls() -> None:
    mock_service = MagicMock()
    mock_service.events().insert().execute.return_value = {
        "id": "evt-123",
        "hangoutLink": "https://meet.google.com/abc-defg-hij",
    }
    mock_service.events().patch().execute.return_value = {
        "id": "evt-123",
        "hangoutLink": "https://meet.google.com/abc-defg-hij",
    }
    creds = MagicMock()
    with patch("integrations.google_calendar.build", return_value=mock_service):
        created = google_calendar.create_meet_event(
            creds,
            "primary",
            summary="Interview",
            description="Bring questions",
            scheduled_at=utcnow() + timedelta(days=2),
            duration_minutes=45,
            attendee_emails=["ada@example.com", "rec@example.com"],
        )
        assert created.event_id == "evt-123"
        assert created.meet_link == "https://meet.google.com/abc-defg-hij"
        insert_kwargs = mock_service.events().insert.call_args.kwargs
        assert insert_kwargs["conferenceDataVersion"] == 1
        assert insert_kwargs["sendUpdates"] == "all"

        updated = google_calendar.update_meet_event(
            creds,
            "primary",
            "evt-123",
            summary="Rescheduled Interview",
            description=None,
            scheduled_at=utcnow() + timedelta(days=3),
            duration_minutes=60,
            attendee_emails=["ada@example.com"],
        )
        assert updated.event_id == "evt-123"
        assert mock_service.events().patch.call_args.kwargs["sendUpdates"] == "all"

        google_calendar.delete_meet_event(creds, "primary", "evt-123")
        assert mock_service.events().delete.call_args.kwargs["sendUpdates"] == "all"
