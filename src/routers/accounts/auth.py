from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from accounts import service
from accounts.dependencies import get_current_user
from accounts.models import User
from accounts.schemas import (
    ApplicantRegisterRequest,
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    OrganisationRegisterRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RecruiterRegisterRequest,
    RefreshTokenRequest,
    TokenPairResponse,
)
from core.dependencies import get_db, get_mailer
from core.email import EmailSender
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse

router = APIRouter(prefix="/auth", tags=["Auth"], responses=COMMON_ERROR_RESPONSES)


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return ip_address, user_agent


@router.post(
    "/register/applicant",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an applicant account",
)
def register_applicant(
    payload: ApplicantRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthResponse:
    ip_address, user_agent = _client_meta(request)
    return service.register_applicant(db, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/register/organisation",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an organisation owner and create an organisation workspace",
)
def register_organisation(
    payload: OrganisationRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthResponse:
    ip_address, user_agent = _client_meta(request)
    return service.register_organisation_owner(
        db, payload, ip_address=ip_address, user_agent=user_agent
    )


@router.post(
    "/register/recruiter",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an independent recruiter with a personal workspace",
)
def register_recruiter(
    payload: RecruiterRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthResponse:
    ip_address, user_agent = _client_meta(request)
    return service.register_independent_recruiter(
        db, payload, ip_address=ip_address, user_agent=user_agent
    )


@router.post("/login", response_model=AuthResponse, summary="Sign in with email and password")
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthResponse:
    ip_address, user_agent = _client_meta(request)
    return service.login_user(db, payload, ip_address=ip_address, user_agent=user_agent)


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    summary="Rotate refresh token and obtain new access/refresh tokens",
)
def refresh(
    payload: RefreshTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenPairResponse:
    ip_address, user_agent = _client_meta(request)
    return service.refresh_tokens(
        db, payload.refresh_token, ip_address=ip_address, user_agent=user_agent
    )


@router.post("/logout", response_model=MessageResponse, summary="Revoke a refresh token")
def logout(payload: LogoutRequest, db: Session = Depends(get_db)) -> MessageResponse:
    service.logout_user(db, payload.refresh_token)
    return MessageResponse(message="Signed out successfully.")


@router.post(
    "/logout-all",
    response_model=MessageResponse,
    summary="Revoke all active refresh tokens for the current user",
)
def logout_all(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.logout_all_sessions(db, current_user.id)
    return MessageResponse(message="Signed out from all sessions.")


@router.post(
    "/password-reset/request",
    response_model=MessageResponse,
    summary="Request a password reset OTP code",
)
def request_password_reset(
    payload: PasswordResetRequest,
    db: Session = Depends(get_db),
    mailer: EmailSender = Depends(get_mailer),
) -> MessageResponse:
    service.request_password_reset(db, str(payload.email), mailer)
    return MessageResponse(
        message="If an active account exists for that email, a password reset code has been sent."
    )


@router.post(
    "/password-reset/confirm",
    response_model=MessageResponse,
    summary="Reset password using a 6-digit OTP code",
)
def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.confirm_password_reset(db, str(payload.email), payload.otp, payload.new_password)
    return MessageResponse(message="Password has been reset successfully.")
