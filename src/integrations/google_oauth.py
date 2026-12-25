import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import get_settings
from core.crypto import decrypt_secret, encrypt_secret
from core.database import ensure_utc, utcnow
from core.exceptions import BadRequestError, UnauthorizedError
from integrations.models import GoogleConnection
from integrations.schemas import GoogleAuthUrlResponse, GoogleConnectionStatusResponse

logger = logging.getLogger("seekr.google_oauth")

GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/calendar.events",
]
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_REVOKE_URI = "https://oauth2.googleapis.com/revoke"
STATE_TTL_MINUTES = 10


def _require_google_config() -> tuple[str, str, str]:
    settings = get_settings()
    if (
        not settings.google_client_id.strip()
        or not settings.google_client_secret.strip()
        or not settings.google_redirect_uri.strip()
    ):
        raise BadRequestError(
            "Google OAuth credentials are not configured on the server.",
            code="GOOGLE_NOT_CONFIGURED",
        )
    if not settings.token_encryption_key.strip():
        raise BadRequestError(
            "TOKEN_ENCRYPTION_KEY is not configured on the server.",
            code="ENCRYPTION_NOT_CONFIGURED",
        )
    return (
        settings.google_client_id.strip(),
        settings.google_client_secret.strip(),
        settings.google_redirect_uri.strip(),
    )


def _build_flow(client_id: str, client_secret: str, redirect_uri: str) -> Flow:
    client_config: dict[str, Any] = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": GOOGLE_AUTH_URI,
            "token_uri": GOOGLE_TOKEN_URI,
            "redirect_uris": [redirect_uri],
        }
    }
    return Flow.from_client_config(
        client_config=client_config,
        scopes=GOOGLE_SCOPES,
        redirect_uri=redirect_uri,
    )


def create_oauth_state(user_id: uuid.UUID) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "type": "google_oauth_state",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=STATE_TTL_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_oauth_state(state: str) -> uuid.UUID:
    settings = get_settings()
    try:
        payload = jwt.decode(
            state,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat", "jti", "type"]},
        )
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError(
            "Invalid or expired OAuth state.", code="INVALID_OAUTH_STATE"
        ) from exc

    if payload.get("type") != "google_oauth_state":
        raise UnauthorizedError("Invalid OAuth state type.", code="INVALID_OAUTH_STATE")
    try:
        return uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid OAuth state subject.", code="INVALID_OAUTH_STATE") from exc


def build_authorization_url(user_id: uuid.UUID) -> GoogleAuthUrlResponse:
    client_id, client_secret, redirect_uri = _require_google_config()
    flow = _build_flow(client_id, client_secret, redirect_uri)
    state = create_oauth_state(user_id)
    authorization_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state,
    )
    return GoogleAuthUrlResponse(
        authorization_url=authorization_url,
        expires_in=STATE_TTL_MINUTES * 60,
    )


def _fetch_google_email(credentials: Credentials) -> str:
    service = build("oauth2", "v2", credentials=credentials, cache_discovery=False)
    info = service.userinfo().get().execute()
    email = info.get("email")
    if not email:
        raise BadRequestError(
            "Google account did not return an email address.",
            code="GOOGLE_EMAIL_MISSING",
        )
    return str(email).strip().lower()


def handle_oauth_callback(
    db: Session,
    *,
    code: str,
    state: str,
) -> GoogleConnectionStatusResponse:
    user_id = verify_oauth_state(state)
    client_id, client_secret, redirect_uri = _require_google_config()
    flow = _build_flow(client_id, client_secret, redirect_uri)

    try:
        flow.fetch_token(code=code)
    except Exception as exc:
        logger.warning("Google OAuth token exchange failed: %s", type(exc).__name__)
        raise BadRequestError(
            "Failed to exchange Google authorization code.",
            code="GOOGLE_TOKEN_EXCHANGE_FAILED",
        ) from exc

    credentials = flow.credentials
    if not credentials.token:
        raise BadRequestError(
            "Google did not return an access token.",
            code="GOOGLE_TOKEN_EXCHANGE_FAILED",
        )

    google_email = _fetch_google_email(credentials).strip().lower()
    expires_at = (
        ensure_utc(credentials.expiry)
        if credentials.expiry is not None
        else utcnow() + timedelta(hours=1)
    )
    scopes_str = " ".join(credentials.scopes or GOOGLE_SCOPES)
    encrypted_access = encrypt_secret(credentials.token)
    encrypted_refresh = (
        encrypt_secret(credentials.refresh_token) if credentials.refresh_token else None
    )

    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.user_id == user_id))
    if connection is None:
        connection = GoogleConnection(
            user_id=user_id,
            google_email=google_email,
            encrypted_access_token=encrypted_access,
            encrypted_refresh_token=encrypted_refresh,
            token_expires_at=expires_at,
            scopes=scopes_str,
            calendar_id="primary",
        )
        db.add(connection)
    else:
        connection.google_email = google_email
        connection.encrypted_access_token = encrypted_access
        if encrypted_refresh is not None:
            # Preserve existing refresh token if Google omits it on reconnect.
            connection.encrypted_refresh_token = encrypted_refresh
        connection.token_expires_at = expires_at
        connection.scopes = scopes_str

    db.commit()
    db.refresh(connection)
    return GoogleConnectionStatusResponse(
        connected=True,
        google_email=connection.google_email,
        calendar_id=connection.calendar_id,
        token_expires_at=connection.token_expires_at,
    )


def get_connection_status(db: Session, user_id: uuid.UUID) -> GoogleConnectionStatusResponse:
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.user_id == user_id))
    if connection is None:
        return GoogleConnectionStatusResponse(connected=False)
    return GoogleConnectionStatusResponse(
        connected=True,
        google_email=connection.google_email,
        calendar_id=connection.calendar_id,
        token_expires_at=connection.token_expires_at,
    )


def disconnect_google(db: Session, user_id: uuid.UUID) -> None:
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.user_id == user_id))
    if connection is None:
        return

    token_to_revoke = connection.encrypted_refresh_token or connection.encrypted_access_token
    try:
        raw_token = decrypt_secret(token_to_revoke)
        httpx.post(GOOGLE_REVOKE_URI, params={"token": raw_token}, timeout=10.0)
    except Exception as exc:
        logger.warning("Best-effort Google token revocation failed: %s", type(exc).__name__)

    db.delete(connection)
    db.commit()


def get_valid_credentials(
    db: Session,
    user_id: uuid.UUID,
) -> tuple[Credentials, str] | None:
    """Load and auto-refresh Google credentials for a user. Returns None if not connected."""
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.user_id == user_id))
    if connection is None:
        return None

    settings = get_settings()
    access_token = decrypt_secret(connection.encrypted_access_token)
    refresh_token = (
        decrypt_secret(connection.encrypted_refresh_token)
        if connection.encrypted_refresh_token
        else None
    )
    expiry = ensure_utc(connection.token_expires_at).replace(tzinfo=None)

    credentials = Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri=GOOGLE_TOKEN_URI,
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        scopes=connection.scopes.split(),
        expiry=expiry,
    )

    # Refresh when expired or within 60 seconds of expiry.
    if ensure_utc(connection.token_expires_at) <= utcnow() + timedelta(seconds=60):
        if not refresh_token:
            raise RefreshError("Google access token expired and no refresh token is stored.")
        credentials.refresh(GoogleAuthRequest())
        connection.encrypted_access_token = encrypt_secret(str(credentials.token))
        if credentials.refresh_token:
            connection.encrypted_refresh_token = encrypt_secret(str(credentials.refresh_token))
        connection.token_expires_at = (
            ensure_utc(credentials.expiry)
            if credentials.expiry is not None
            else utcnow() + timedelta(hours=1)
        )
        db.commit()

    return credentials, connection.calendar_id
