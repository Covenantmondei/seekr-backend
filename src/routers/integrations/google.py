from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user
from accounts.models import User
from core.config import get_settings
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse
from integrations import google_oauth
from integrations.schemas import GoogleAuthUrlResponse, GoogleConnectionStatusResponse

router = APIRouter(
    prefix="/integrations/google",
    tags=["Google Integration"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.get(
    "/connect",
    response_model=GoogleAuthUrlResponse,
    summary="Generate Google OAuth authorization URL for Calendar & Meet",
)
def connect_google(current_user: User = Depends(get_current_user)) -> GoogleAuthUrlResponse:
    return google_oauth.build_authorization_url(current_user.id)


@router.get(
    "/callback",
    summary="Handle Google OAuth callback and store encrypted tokens",
    response_model=GoogleConnectionStatusResponse,
)
def google_callback(
    code: str = Query(min_length=1),
    state: str = Query(min_length=1),
    response_format: str | None = Query(default=None, alias="format"),
    db: Session = Depends(get_db),
) -> RedirectResponse | JSONResponse:
    status = google_oauth.handle_oauth_callback(db, code=code, state=state)
    if response_format == "json":
        return JSONResponse(content=status.model_dump(mode="json"))
    settings = get_settings()
    redirect_url = f"{settings.frontend_url.rstrip('/')}/settings/integrations?google=connected"
    return RedirectResponse(url=redirect_url, status_code=302)


@router.get(
    "/status",
    response_model=GoogleConnectionStatusResponse,
    summary="Check whether the current user has a connected Google account",
)
def google_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GoogleConnectionStatusResponse:
    return google_oauth.get_connection_status(db, current_user.id)


@router.delete(
    "/disconnect",
    response_model=MessageResponse,
    summary="Revoke and disconnect the current user's Google account",
)
def disconnect_google(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    google_oauth.disconnect_google(db, current_user.id)
    return MessageResponse(message="Google account disconnected.")
