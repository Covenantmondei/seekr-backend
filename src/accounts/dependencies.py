import uuid
from collections.abc import Callable

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from applicants.models import ApplicantProfile
from core.dependencies import get_db
from core.exceptions import ForbiddenError, UnauthorizedError
from core.security import decode_token
from organisations.models import Organisation, OrganisationMember, OrganisationRole

jwt_auth_scheme = HTTPBearer(scheme_name="HttpJwtAuth", auto_error=False)
permission_auth_scheme = HTTPBearer(scheme_name="PermissionAuth", auto_error=False)


def _resolve_user(
    credentials: HTTPAuthorizationCredentials | None,
    db: Session,
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication credentials were not provided.")

    payload = decode_token(credentials.credentials, expected_type="access")
    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid token subject.", code="INVALID_TOKEN") from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError("User account is inactive or unavailable.", code="ACCOUNT_INACTIVE")
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(jwt_auth_scheme),
    db: Session = Depends(get_db),
) -> User:
    return _resolve_user(credentials, db)


def get_permission_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(permission_auth_scheme),
    db: Session = Depends(get_db),
) -> User:
    return _resolve_user(credentials, db)


def require_platform_admin(
    current_user: User = Depends(get_permission_user),
) -> User:
    if not current_user.is_platform_admin:
        raise ForbiddenError(
            "Platform administrator privileges are required.",
            code="PLATFORM_ADMIN_REQUIRED",
        )
    return current_user


def require_applicant(
    current_user: User = Depends(get_permission_user),
    db: Session = Depends(get_db),
) -> ApplicantProfile:
    profile = db.scalar(select(ApplicantProfile).where(ApplicantProfile.user_id == current_user.id))
    if profile is None:
        raise ForbiddenError(
            "An applicant profile is required for this action.",
            code="APPLICANT_PROFILE_REQUIRED",
        )
    return profile


def require_org_role(
    *allowed_roles: OrganisationRole,
) -> Callable[..., OrganisationMember]:
    def _dependency(
        org_id: uuid.UUID,
        current_user: User = Depends(get_permission_user),
        db: Session = Depends(get_db),
    ) -> OrganisationMember:
        membership = db.scalar(
            select(OrganisationMember)
            .join(Organisation, Organisation.id == OrganisationMember.organisation_id)
            .where(
                OrganisationMember.organisation_id == org_id,
                OrganisationMember.user_id == current_user.id,
                OrganisationMember.is_active.is_(True),
                Organisation.deleted_at.is_(None),
            )
        )
        if membership is None:
            raise ForbiddenError(
                "You do not have access to this organisation.",
                code="ORG_ACCESS_DENIED",
            )
        if allowed_roles and membership.role not in allowed_roles:
            raise ForbiddenError(
                "Your organisation role does not permit this action.",
                code="INSUFFICIENT_ORG_ROLE",
            )
        return membership

    return _dependency
