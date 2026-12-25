import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from accounts.models import User
from audit.service import record_audit_log
from core.config import get_settings
from core.database import ensure_utc, utcnow
from core.email import EmailSender, build_organisation_invitation_email
from core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from core.security import generate_opaque_token, hash_token
from core.storage import FileStorage, validate_image_file
from organisations.models import (
    InvitationStatus,
    Organisation,
    OrganisationInvitation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)
from organisations.schemas import (
    InvitationCreateRequest,
    OrganisationCreateRequest,
    OrganisationMemberResponse,
    OrganisationUpdateRequest,
    OrganisationWithRoleResponse,
)
from organisations.utils import generate_unique_org_slug


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _get_active_org_or_404(db: Session, org_id: uuid.UUID) -> Organisation:
    org = db.scalar(
        select(Organisation).where(
            Organisation.id == org_id,
            Organisation.deleted_at.is_(None),
        )
    )
    if org is None:
        raise NotFoundError("Organisation not found.", code="ORG_NOT_FOUND")
    return org


def _count_active_owners(db: Session, org_id: uuid.UUID) -> int:
    count = db.scalar(
        select(func.count(OrganisationMember.id)).where(
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.role == OrganisationRole.OWNER,
            OrganisationMember.is_active.is_(True),
        )
    )
    return int(count or 0)


def _to_member_response(member: OrganisationMember) -> OrganisationMemberResponse:
    return OrganisationMemberResponse(
        id=member.id,
        organisation_id=member.organisation_id,
        user_id=member.user_id,
        email=member.user.email,
        full_name=member.user.full_name,
        phone=member.user.phone,
        role=member.role,
        is_active=member.is_active,
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


def _expire_overdue_invitations(db: Session, org_id: uuid.UUID | None = None) -> int:
    now = utcnow()
    stmt = (
        update(OrganisationInvitation)
        .where(
            OrganisationInvitation.status == InvitationStatus.PENDING,
            OrganisationInvitation.expires_at <= now,
        )
        .values(status=InvitationStatus.EXPIRED)
    )
    if org_id is not None:
        stmt = stmt.where(OrganisationInvitation.organisation_id == org_id)
    result = db.execute(stmt)
    return int(result.rowcount or 0)


def create_organisation(
    db: Session,
    user: User,
    payload: OrganisationCreateRequest,
) -> OrganisationWithRoleResponse:
    organisation = Organisation(
        name=payload.name,
        slug=generate_unique_org_slug(db, payload.name),
        description=payload.description,
        website=payload.website,
        industry=payload.industry,
        location=payload.location,
        logo_url=payload.logo_url,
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
    record_audit_log(
        db,
        action="organisation.created",
        resource_type="organisation",
        resource_id=organisation.id,
        user_id=user.id,
        organisation_id=organisation.id,
        details={"name": organisation.name, "slug": organisation.slug},
    )
    db.commit()
    db.refresh(organisation)

    return OrganisationWithRoleResponse(
        **{
            col: getattr(organisation, col)
            for col in (
                "id",
                "name",
                "slug",
                "description",
                "website",
                "industry",
                "location",
                "logo_url",
                "status",
                "is_personal",
                "verified_at",
                "suspended_at",
                "suspension_reason",
                "created_at",
                "updated_at",
            )
        },
        role=membership.role,
    )


def list_user_organisations(db: Session, user_id: uuid.UUID) -> list[OrganisationWithRoleResponse]:
    rows = db.execute(
        select(Organisation, OrganisationMember.role)
        .join(OrganisationMember, OrganisationMember.organisation_id == Organisation.id)
        .where(
            OrganisationMember.user_id == user_id,
            OrganisationMember.is_active.is_(True),
            Organisation.deleted_at.is_(None),
        )
        .order_by(Organisation.created_at.desc())
    ).all()
    return [
        OrganisationWithRoleResponse(
            id=org.id,
            name=org.name,
            slug=org.slug,
            description=org.description,
            website=org.website,
            industry=org.industry,
            location=org.location,
            logo_url=org.logo_url,
            status=org.status,
            is_personal=org.is_personal,
            verified_at=org.verified_at,
            suspended_at=org.suspended_at,
            suspension_reason=org.suspension_reason,
            created_at=org.created_at,
            updated_at=org.updated_at,
            role=role,
        )
        for org, role in rows
    ]


def get_organisation(db: Session, org_id: uuid.UUID) -> Organisation:
    return _get_active_org_or_404(db, org_id)


def update_organisation(
    db: Session,
    org_id: uuid.UUID,
    payload: OrganisationUpdateRequest,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> Organisation:
    org = _get_active_org_or_404(db, org_id)
    updates = payload.model_dump(exclude_unset=True)
    changed_fields: list[str] = []
    for field, value in updates.items():
        if field == "name" and value is None:
            continue
        setattr(org, field, value)
        changed_fields.append(field)
    record_audit_log(
        db,
        action="organisation.updated",
        resource_type="organisation",
        resource_id=org.id,
        user_id=actor_user_id,
        organisation_id=org.id,
        details={"fields": changed_fields},
    )
    db.commit()
    db.refresh(org)
    return org


def upload_organisation_logo(
    db: Session,
    org_id: uuid.UUID,
    storage: FileStorage,
    *,
    data: bytes,
) -> Organisation:
    settings = get_settings()
    content_type = validate_image_file(
        data,
        max_size_bytes=settings.max_logo_size_bytes,
        max_size_mb=settings.max_logo_size_mb,
    )
    org = _get_active_org_or_404(db, org_id)
    old_public_id = org.logo_public_id

    new_key = f"logos/{org.id}/{uuid.uuid4()}"
    asset = storage.save_public_image(new_key, data, content_type)
    try:
        org.logo_url = asset.url
        org.logo_public_id = asset.key
        db.commit()
        db.refresh(org)
    except Exception:
        db.rollback()
        storage.delete(asset.key, resource_type="image")
        raise

    if old_public_id and old_public_id != asset.key:
        storage.delete(old_public_id, resource_type="image")
    return org


def delete_organisation_logo(
    db: Session,
    org_id: uuid.UUID,
    storage: FileStorage,
) -> Organisation:
    org = _get_active_org_or_404(db, org_id)
    old_public_id = org.logo_public_id
    org.logo_url = None
    org.logo_public_id = None
    db.commit()
    db.refresh(org)
    if old_public_id:
        storage.delete(old_public_id, resource_type="image")
    return org


def list_members(db: Session, org_id: uuid.UUID) -> list[OrganisationMemberResponse]:
    members = db.scalars(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.is_active.is_(True),
        )
        .options(selectinload(OrganisationMember.user))
        .order_by(OrganisationMember.created_at.asc())
    ).all()
    return [_to_member_response(member) for member in members]


def update_member_role(
    db: Session,
    org_id: uuid.UUID,
    member_id: uuid.UUID,
    actor: OrganisationMember,
    new_role: OrganisationRole,
) -> OrganisationMemberResponse:
    member = db.scalar(
        select(OrganisationMember)
        .where(
            OrganisationMember.id == member_id,
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.is_active.is_(True),
        )
        .options(selectinload(OrganisationMember.user))
    )
    if member is None:
        raise NotFoundError("Organisation member not found.", code="MEMBER_NOT_FOUND")

    if (
        member.role == OrganisationRole.OWNER or new_role == OrganisationRole.OWNER
    ) and actor.role != OrganisationRole.OWNER:
        raise ForbiddenError(
            "Only organisation owners can assign or change the owner role.",
            code="OWNER_ROLE_REQUIRED",
        )

    if (
        member.role == OrganisationRole.OWNER
        and new_role != OrganisationRole.OWNER
        and _count_active_owners(db, org_id) <= 1
    ):
        raise BadRequestError(
            "Cannot demote the last active organisation owner.",
            code="LAST_OWNER_REQUIRED",
        )

    old_role = member.role
    member.role = new_role
    record_audit_log(
        db,
        action="member.role_changed",
        resource_type="organisation_member",
        resource_id=member.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={
            "target_user_id": str(member.user_id),
            "from_role": old_role.value,
            "to_role": new_role.value,
        },
    )
    db.commit()
    db.refresh(member)
    return _to_member_response(member)


def remove_member(
    db: Session,
    org_id: uuid.UUID,
    member_id: uuid.UUID,
    actor: OrganisationMember,
) -> None:
    member = db.scalar(
        select(OrganisationMember).where(
            OrganisationMember.id == member_id,
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.is_active.is_(True),
        )
    )
    if member is None:
        raise NotFoundError("Organisation member not found.", code="MEMBER_NOT_FOUND")

    is_self = member.id == actor.id
    if not is_self and actor.role not in (OrganisationRole.OWNER, OrganisationRole.ADMIN):
        raise ForbiddenError(
            "Your organisation role does not permit removing other members.",
            code="INSUFFICIENT_ORG_ROLE",
        )

    if member.role == OrganisationRole.OWNER and actor.role != OrganisationRole.OWNER:
        raise ForbiddenError(
            "Only an organisation owner can remove another owner.",
            code="OWNER_ROLE_REQUIRED",
        )

    if member.role == OrganisationRole.OWNER and _count_active_owners(db, org_id) <= 1:
        raise BadRequestError(
            "Cannot remove the last active organisation owner.",
            code="LAST_OWNER_REQUIRED",
        )

    member.is_active = False
    record_audit_log(
        db,
        action="member.removed",
        resource_type="organisation_member",
        resource_id=member.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={"target_user_id": str(member.user_id), "self_removal": is_self},
    )
    db.commit()


def create_invitation(
    db: Session,
    org_id: uuid.UUID,
    actor: OrganisationMember,
    payload: InvitationCreateRequest,
    mailer: EmailSender,
) -> OrganisationInvitation:
    org = _get_active_org_or_404(db, org_id)
    if org.is_personal:
        raise BadRequestError(
            "Personal recruiter workspaces cannot invite additional members.",
            code="PERSONAL_ORG_NO_INVITES",
        )

    if payload.role == OrganisationRole.OWNER and actor.role != OrganisationRole.OWNER:
        raise ForbiddenError(
            "Only an organisation owner can invite another owner.",
            code="OWNER_ROLE_REQUIRED",
        )

    email = _normalize_email(str(payload.email))
    existing_member = db.scalar(
        select(OrganisationMember.id)
        .join(User, User.id == OrganisationMember.user_id)
        .where(
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.is_active.is_(True),
            User.email == email,
        )
    )
    if existing_member is not None:
        raise ConflictError(
            "This user is already an active member of the organisation.",
            code="ALREADY_MEMBER",
        )

    now = utcnow()
    # Revoke any previous pending invitation for the same email in this org.
    db.execute(
        update(OrganisationInvitation)
        .where(
            OrganisationInvitation.organisation_id == org_id,
            OrganisationInvitation.email == email,
            OrganisationInvitation.status == InvitationStatus.PENDING,
        )
        .values(status=InvitationStatus.REVOKED)
    )

    settings = get_settings()
    raw_token = generate_opaque_token()
    invitation = OrganisationInvitation(
        organisation_id=org_id,
        email=email,
        role=payload.role,
        token_hash=hash_token(raw_token),
        status=InvitationStatus.PENDING,
        expires_at=now + timedelta(days=settings.invitation_expire_days),
        invited_by_user_id=actor.user_id,
    )
    db.add(invitation)
    db.flush()

    email_msg = build_organisation_invitation_email(
        to=email,
        organisation_name=org.name,
        role=payload.role.value,
        token=raw_token,
        expires_days=settings.invitation_expire_days,
        frontend_url=settings.frontend_url,
    )
    mailer.send(email_msg)
    record_audit_log(
        db,
        action="invitation.created",
        resource_type="organisation_invitation",
        resource_id=invitation.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={"email": email, "role": payload.role.value},
    )
    db.commit()
    db.refresh(invitation)
    return invitation


def list_invitations(
    db: Session,
    org_id: uuid.UUID,
    status_filter: InvitationStatus | None = None,
) -> list[OrganisationInvitation]:
    if _expire_overdue_invitations(db, org_id=org_id) > 0:
        db.commit()

    stmt = select(OrganisationInvitation).where(OrganisationInvitation.organisation_id == org_id)
    if status_filter is not None:
        stmt = stmt.where(OrganisationInvitation.status == status_filter)
    stmt = stmt.order_by(OrganisationInvitation.created_at.desc())
    return list(db.scalars(stmt).all())


def revoke_invitation(
    db: Session,
    org_id: uuid.UUID,
    invitation_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> OrganisationInvitation:
    invitation = db.scalar(
        select(OrganisationInvitation).where(
            OrganisationInvitation.id == invitation_id,
            OrganisationInvitation.organisation_id == org_id,
        )
    )
    if invitation is None:
        raise NotFoundError("Invitation not found.", code="INVITATION_NOT_FOUND")

    if invitation.status != InvitationStatus.PENDING:
        raise BadRequestError(
            "Only pending invitations can be revoked.",
            code="INVITATION_NOT_PENDING",
        )

    invitation.status = InvitationStatus.REVOKED
    record_audit_log(
        db,
        action="invitation.revoked",
        resource_type="organisation_invitation",
        resource_id=invitation.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"email": invitation.email},
    )
    db.commit()
    db.refresh(invitation)
    return invitation


def accept_invitation(
    db: Session,
    user: User,
    raw_token: str,
) -> OrganisationMemberResponse:
    invitation = db.scalar(
        select(OrganisationInvitation)
        .where(OrganisationInvitation.token_hash == hash_token(raw_token))
        .options(selectinload(OrganisationInvitation.organisation))
    )
    if invitation is None:
        raise BadRequestError("Invitation token is invalid.", code="INVALID_INVITATION_TOKEN")

    if invitation.organisation.deleted_at is not None:
        raise NotFoundError("Organisation no longer exists.", code="ORG_NOT_FOUND")

    if invitation.status != InvitationStatus.PENDING:
        raise BadRequestError(
            f"Invitation is no longer active (status: {invitation.status.value}).",
            code="INVITATION_NOT_PENDING",
        )

    now = utcnow()
    if ensure_utc(invitation.expires_at) <= now:
        invitation.status = InvitationStatus.EXPIRED
        db.commit()
        raise BadRequestError("Invitation has expired.", code="INVITATION_EXPIRED")

    if _normalize_email(user.email) != _normalize_email(invitation.email):
        raise ForbiddenError(
            "This invitation was sent to a different email address.",
            code="INVITATION_EMAIL_MISMATCH",
        )

    existing = db.scalar(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id == invitation.organisation_id,
            OrganisationMember.user_id == user.id,
        )
        .options(selectinload(OrganisationMember.user))
    )
    if existing is not None:
        if existing.is_active:
            raise ConflictError(
                "You are already an active member of this organisation.",
                code="ALREADY_MEMBER",
            )
        existing.is_active = True
        existing.role = invitation.role
        member = existing
    else:
        member = OrganisationMember(
            organisation_id=invitation.organisation_id,
            user_id=user.id,
            role=invitation.role,
            is_active=True,
        )
        db.add(member)
        db.flush()
        member.user = user

    invitation.status = InvitationStatus.ACCEPTED
    invitation.accepted_at = now
    record_audit_log(
        db,
        action="invitation.accepted",
        resource_type="organisation_invitation",
        resource_id=invitation.id,
        user_id=user.id,
        organisation_id=invitation.organisation_id,
        details={"role": invitation.role.value},
    )
    db.commit()
    db.refresh(member)
    return _to_member_response(member)
