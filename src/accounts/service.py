import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from accounts.models import AuthToken, AuthTokenType, User
from accounts.schemas import (
    ApplicantRegisterRequest,
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    MeResponse,
    OrganisationMembershipSummary,
    OrganisationRegisterRequest,
    RecruiterRegisterRequest,
    TokenPairResponse,
    UpdateMeRequest,
    UserResponse,
)
from applicants.models import ApplicantProfile
from audit.service import record_audit_log
from core.config import get_settings
from core.database import utcnow
from core.email import EmailSender, build_password_reset_email
from core.exceptions import BadRequestError, ConflictError, UnauthorizedError
from core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_otp,
    hash_otp,
    hash_password,
    hash_token,
    verify_otp,
    verify_password,
)
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)
from organisations.utils import generate_unique_org_slug


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _ensure_utc(dt: datetime) -> datetime:
    """SQLite may return naive datetimes even for timezone=True columns."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _ensure_email_available(db: Session, email: str) -> None:
    existing = db.scalar(select(User.id).where(User.email == email))
    if existing is not None:
        raise ConflictError(
            "An account with this email already exists.",
            code="EMAIL_ALREADY_REGISTERED",
        )


def _issue_token_pair(
    db: Session,
    user: User,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    settings = get_settings()
    access_token, _ = create_access_token(user.id)
    refresh_token, refresh_expires_at = create_refresh_token(user.id)

    db.add(
        AuthToken(
            user_id=user.id,
            token_type=AuthTokenType.REFRESH,
            token_hash=hash_token(refresh_token),
            expires_at=refresh_expires_at,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    )
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
    )


def _revoke_all_refresh_tokens(db: Session, user_id: uuid.UUID) -> int:
    now = utcnow()
    result = db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == user_id,
            AuthToken.token_type == AuthTokenType.REFRESH,
            AuthToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    return int(result.rowcount or 0)


def _membership_summary(
    organisation: Organisation,
    role: OrganisationRole,
) -> OrganisationMembershipSummary:
    return OrganisationMembershipSummary(
        organisation_id=organisation.id,
        organisation_name=organisation.name,
        organisation_slug=organisation.slug,
        organisation_status=organisation.status,
        is_personal=organisation.is_personal,
        role=role,
    )


def register_applicant(
    db: Session,
    payload: ApplicantRegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    email = _normalize_email(str(payload.email))
    _ensure_email_available(db, email)

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        phone=payload.phone,
    )
    db.add(user)
    db.flush()

    db.add(ApplicantProfile(user_id=user.id))
    tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    record_audit_log(
        db,
        action="auth.register",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        details={"account_type": "applicant", "email": email},
        ip_address=ip_address,
    )

    db.commit()
    db.refresh(user)
    return AuthResponse(user=UserResponse.model_validate(user), tokens=tokens)


def register_organisation_owner(
    db: Session,
    payload: OrganisationRegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    email = _normalize_email(str(payload.email))
    _ensure_email_available(db, email)

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        phone=payload.phone,
    )
    db.add(user)
    db.flush()

    organisation = Organisation(
        name=payload.organisation_name,
        slug=generate_unique_org_slug(db, payload.organisation_name),
        website=payload.organisation_website,
        industry=payload.organisation_industry,
        location=payload.organisation_location,
        status=OrganisationStatus.PENDING,
        is_personal=False,
    )
    db.add(organisation)
    db.flush()

    membership = OrganisationMember(
        organisation_id=organisation.id,
        user_id=user.id,
        role=OrganisationRole.OWNER,
    )
    db.add(membership)

    tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    record_audit_log(
        db,
        action="auth.register",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        organisation_id=organisation.id,
        details={
            "account_type": (
                "independent_recruiter" if organisation.is_personal else "organisation_owner"
            ),
            "email": email,
        },
        ip_address=ip_address,
    )

    db.commit()
    db.refresh(user)
    db.refresh(organisation)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        tokens=tokens,
        organisation=_membership_summary(organisation, membership.role),
    )


def register_independent_recruiter(
    db: Session,
    payload: RecruiterRegisterRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    email = _normalize_email(str(payload.email))
    _ensure_email_available(db, email)

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        phone=payload.phone,
    )
    db.add(user)
    db.flush()

    workspace_name = payload.workspace_name.strip() if payload.workspace_name else payload.full_name
    organisation = Organisation(
        name=workspace_name,
        slug=generate_unique_org_slug(db, workspace_name),
        status=OrganisationStatus.PENDING,
        is_personal=True,
    )
    db.add(organisation)
    db.flush()

    membership = OrganisationMember(
        organisation_id=organisation.id,
        user_id=user.id,
        role=OrganisationRole.OWNER,
    )
    db.add(membership)

    tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    record_audit_log(
        db,
        action="auth.register",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        organisation_id=organisation.id,
        details={
            "account_type": (
                "independent_recruiter" if organisation.is_personal else "organisation_owner"
            ),
            "email": email,
        },
        ip_address=ip_address,
    )

    db.commit()
    db.refresh(user)
    db.refresh(organisation)
    return AuthResponse(
        user=UserResponse.model_validate(user),
        tokens=tokens,
        organisation=_membership_summary(organisation, membership.role),
    )


def login_user(
    db: Session,
    payload: LoginRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuthResponse:
    email = _normalize_email(str(payload.email))
    user = db.scalar(select(User).where(User.email == email))

    if user is None or not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError(
            "Invalid email or password.",
            code="INVALID_CREDENTIALS",
        )

    if not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError(
            "This account is inactive or has been deactivated.",
            code="ACCOUNT_INACTIVE",
        )

    tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    record_audit_log(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        details={"email": email},
        ip_address=ip_address,
    )
    db.commit()
    return AuthResponse(user=UserResponse.model_validate(user), tokens=tokens)


def refresh_tokens(
    db: Session,
    raw_refresh_token: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    jwt_payload = decode_token(raw_refresh_token, expected_type="refresh")
    token_hash_value = hash_token(raw_refresh_token)

    stored_token = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == token_hash_value,
            AuthToken.token_type == AuthTokenType.REFRESH,
        )
    )
    if stored_token is None:
        raise UnauthorizedError("Invalid refresh token.", code="INVALID_REFRESH_TOKEN")

    now = utcnow()
    if stored_token.revoked_at is not None or stored_token.used_at is not None:
        # Token reuse detected: revoke all active sessions for this user.
        _revoke_all_refresh_tokens(db, stored_token.user_id)
        db.commit()
        raise UnauthorizedError(
            "Refresh token has already been used or revoked. Please sign in again.",
            code="REFRESH_TOKEN_REUSED",
        )

    if _ensure_utc(stored_token.expires_at) <= now:
        stored_token.revoked_at = now
        db.commit()
        raise UnauthorizedError("Refresh token has expired.", code="TOKEN_EXPIRED")

    user_id = uuid.UUID(jwt_payload["sub"])
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        stored_token.revoked_at = now
        db.commit()
        raise UnauthorizedError("Account is inactive or unavailable.", code="ACCOUNT_INACTIVE")

    stored_token.used_at = now
    stored_token.revoked_at = now
    new_tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    db.commit()
    return new_tokens


def logout_user(
    db: Session,
    raw_refresh_token: str,
    *,
    ip_address: str | None = None,
) -> None:
    token_hash_value = hash_token(raw_refresh_token)
    stored_token = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == token_hash_value,
            AuthToken.token_type == AuthTokenType.REFRESH,
        )
    )
    if stored_token is not None and stored_token.revoked_at is None:
        stored_token.revoked_at = utcnow()
        record_audit_log(
            db,
            action="auth.logout",
            resource_type="user",
            resource_id=stored_token.user_id,
            user_id=stored_token.user_id,
            ip_address=ip_address,
        )
        db.commit()


def logout_all_sessions(
    db: Session,
    user_id: uuid.UUID,
    *,
    ip_address: str | None = None,
) -> int:
    revoked_count = _revoke_all_refresh_tokens(db, user_id)
    record_audit_log(
        db,
        action="auth.logout_all",
        resource_type="user",
        resource_id=user_id,
        user_id=user_id,
        details={"revoked_sessions": revoked_count},
        ip_address=ip_address,
    )
    db.commit()
    return revoked_count


def request_password_reset(
    db: Session,
    email: str,
    mailer: EmailSender,
    *,
    ip_address: str | None = None,
) -> None:
    normalized = _normalize_email(email)
    user = db.scalar(
        select(User).where(
            User.email == normalized,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if user is None:
        return

    settings = get_settings()
    now = utcnow()
    db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.token_type == AuthTokenType.PASSWORD_RESET,
            AuthToken.used_at.is_(None),
            AuthToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )

    token_id = uuid.uuid4()
    otp = generate_otp(settings.password_reset_otp_length)
    db.add(
        AuthToken(
            id=token_id,
            user_id=user.id,
            token_type=AuthTokenType.PASSWORD_RESET,
            token_hash=hash_otp(token_id, otp),
            expires_at=now + timedelta(minutes=settings.password_reset_otp_expire_minutes),
        )
    )
    email_msg = build_password_reset_email(
        to=user.email,
        full_name=user.full_name,
        otp=otp,
        expires_minutes=settings.password_reset_otp_expire_minutes,
    )
    mailer.send(email_msg)
    record_audit_log(
        db,
        action="auth.password_reset_requested",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        details={"email": user.email},
        ip_address=ip_address,
    )
    db.commit()


def confirm_password_reset(
    db: Session,
    email: str,
    otp: str,
    new_password: str,
    *,
    ip_address: str | None = None,
) -> None:
    settings = get_settings()
    normalized = _normalize_email(email)
    user = db.scalar(
        select(User).where(
            User.email == normalized,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if user is None:
        raise BadRequestError(
            "Invalid or expired password reset code.",
            code="INVALID_RESET_OTP",
        )

    token_record = db.scalar(
        select(AuthToken)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.token_type == AuthTokenType.PASSWORD_RESET,
            AuthToken.used_at.is_(None),
            AuthToken.revoked_at.is_(None),
        )
        .order_by(AuthToken.created_at.desc())
    )
    if token_record is None:
        raise BadRequestError(
            "Invalid or expired password reset code.",
            code="INVALID_RESET_OTP",
        )

    now = utcnow()
    if _ensure_utc(token_record.expires_at) <= now:
        token_record.revoked_at = now
        db.commit()
        raise BadRequestError("Password reset code has expired.", code="OTP_EXPIRED")

    if not verify_otp(token_record.id, otp.strip(), token_record.token_hash):
        token_record.failed_attempts += 1
        if token_record.failed_attempts >= settings.password_reset_otp_max_attempts:
            token_record.revoked_at = now
            db.commit()
            raise BadRequestError(
                "Too many invalid attempts. Please request a new password reset code.",
                code="OTP_MAX_ATTEMPTS_EXCEEDED",
            )
        db.commit()
        raise BadRequestError(
            "Invalid password reset code.",
            code="INVALID_RESET_OTP",
        )

    token_record.used_at = now
    user.password_hash = hash_password(new_password)
    _revoke_all_refresh_tokens(db, user.id)
    record_audit_log(
        db,
        action="auth.password_reset_confirmed",
        resource_type="user",
        resource_id=user.id,
        user_id=user.id,
        details={"email": user.email},
        ip_address=ip_address,
    )
    db.commit()


def get_me(db: Session, user_id: uuid.UUID) -> MeResponse:
    stmt = (
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.applicant_profile),
            selectinload(User.organisation_memberships).selectinload(
                OrganisationMember.organisation
            ),
        )
    )
    user = db.scalar(stmt)
    if user is None:
        raise UnauthorizedError("User not found.", code="UNAUTHORIZED")

    organisations = [
        _membership_summary(membership.organisation, membership.role)
        for membership in user.organisation_memberships
        if membership.is_active and membership.organisation.deleted_at is None
    ]
    return MeResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        is_active=user.is_active,
        is_platform_admin=user.is_platform_admin,
        created_at=user.created_at,
        updated_at=user.updated_at,
        has_applicant_profile=user.applicant_profile is not None,
        applicant_profile_id=user.applicant_profile.id if user.applicant_profile else None,
        organisations=organisations,
    )


def update_me(db: Session, user: User, payload: UpdateMeRequest) -> User:
    if payload.full_name is not None:
        user.full_name = payload.full_name
    if "phone" in payload.model_fields_set:
        user.phone = payload.phone
    db.commit()
    db.refresh(user)
    return user


def change_password(
    db: Session,
    user: User,
    payload: ChangePasswordRequest,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> TokenPairResponse:
    if not verify_password(payload.current_password, user.password_hash):
        raise BadRequestError("Current password is incorrect.", code="INVALID_PASSWORD")

    user.password_hash = hash_password(payload.new_password)
    _revoke_all_refresh_tokens(db, user.id)
    new_tokens = _issue_token_pair(db, user, ip_address=ip_address, user_agent=user_agent)
    db.commit()
    return new_tokens
