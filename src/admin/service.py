import uuid

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from admin.schemas import AdminOrganisationActionResponse, AdminOrganisationResponse
from audit.service import record_audit_log
from core.database import utcnow
from core.email import EmailSender, build_organisation_status_email
from core.exceptions import NotFoundError
from core.pagination import PaginatedResponse
from jobs.models import Job, JobStatus
from notifications.service import create_notification_records, dispatch_email
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)


def _get_org_or_404(db: Session, org_id: uuid.UUID) -> Organisation:
    org = db.scalar(
        select(Organisation).where(Organisation.id == org_id, Organisation.deleted_at.is_(None))
    )
    if org is None:
        raise NotFoundError("Organisation not found.", code="ORG_NOT_FOUND")
    return org


def _bulk_org_stats(
    db: Session,
    org_ids: list[uuid.UUID],
) -> tuple[
    dict[uuid.UUID, int], dict[uuid.UUID, int], dict[uuid.UUID, int], dict[uuid.UUID, list[str]]
]:
    if not org_ids:
        return {}, {}, {}, {}

    member_counts = {
        org_id: int(count)
        for org_id, count in db.execute(
            select(OrganisationMember.organisation_id, func.count(OrganisationMember.id))
            .where(
                OrganisationMember.organisation_id.in_(org_ids),
                OrganisationMember.is_active.is_(True),
            )
            .group_by(OrganisationMember.organisation_id)
        ).all()
    }
    job_counts = {
        org_id: int(count)
        for org_id, count in db.execute(
            select(Job.organisation_id, func.count(Job.id))
            .where(Job.organisation_id.in_(org_ids), Job.deleted_at.is_(None))
            .group_by(Job.organisation_id)
        ).all()
    }
    active_job_counts = {
        org_id: int(count)
        for org_id, count in db.execute(
            select(Job.organisation_id, func.count(Job.id))
            .where(
                Job.organisation_id.in_(org_ids),
                Job.deleted_at.is_(None),
                Job.status == JobStatus.PUBLISHED,
            )
            .group_by(Job.organisation_id)
        ).all()
    }
    owner_rows = db.scalars(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id.in_(org_ids),
            OrganisationMember.role == OrganisationRole.OWNER,
            OrganisationMember.is_active.is_(True),
        )
        .options(selectinload(OrganisationMember.user))
    ).all()
    owner_emails: dict[uuid.UUID, list[str]] = {}
    for row in owner_rows:
        owner_emails.setdefault(row.organisation_id, []).append(row.user.email)

    return member_counts, job_counts, active_job_counts, owner_emails


def _to_admin_org_response(
    org: Organisation,
    *,
    member_count: int,
    job_count: int,
    active_job_count: int,
    owner_emails: list[str],
) -> AdminOrganisationResponse:
    return AdminOrganisationResponse(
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
        member_count=member_count,
        job_count=job_count,
        active_job_count=active_job_count,
        owner_emails=sorted(owner_emails),
        created_at=org.created_at,
        updated_at=org.updated_at,
    )


def _notify_org_owners(
    db: Session,
    org: Organisation,
    *,
    status: str,
    reason: str | None = None,
    paused_jobs_count: int = 0,
    mailer: EmailSender | None = None,
) -> None:
    owners = db.scalars(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id == org.id,
            OrganisationMember.role == OrganisationRole.OWNER,
            OrganisationMember.is_active.is_(True),
        )
        .options(selectinload(OrganisationMember.user))
    ).all()
    owner_users = [m.user for m in owners if m.user.is_active and m.user.deleted_at is None]
    if not owner_users:
        return

    if status == "verified":
        event_type = "organisation_verified"
        title = f"Organisation verified: {org.name}"
        body = f"'{org.name}' has been verified. You can now publish job vacancies."
    else:
        event_type = "organisation_suspended"
        title = f"Organisation suspended: {org.name}"
        body = (
            f"'{org.name}' has been suspended ({reason}). "
            f"{paused_jobs_count} published job(s) were paused."
        )

    create_notification_records(
        db,
        [u.id for u in owner_users],
        event_type=event_type,
        title=title,
        body=body,
        payload={
            "organisation_id": str(org.id),
            "status": status,
            "reason": reason,
            "paused_jobs_count": paused_jobs_count,
        },
    )
    for user in owner_users:
        dispatch_email(
            build_organisation_status_email(
                to=user.email,
                recipient_name=user.full_name,
                organisation_name=org.name,
                status=status,
                reason=reason,
                paused_jobs_count=paused_jobs_count,
            ),
            mailer=mailer,
        )


def list_organisations(
    db: Session,
    *,
    status_filter: OrganisationStatus | None = None,
    is_personal: bool | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[AdminOrganisationResponse]:
    base = select(Organisation).where(Organisation.deleted_at.is_(None))
    if status_filter is not None:
        base = base.where(Organisation.status == status_filter)
    if is_personal is not None:
        base = base.where(Organisation.is_personal.is_(is_personal))
    if q:
        pattern = f"%{q.strip()}%"
        base = base.where(
            or_(
                Organisation.name.ilike(pattern),
                Organisation.slug.ilike(pattern),
                Organisation.industry.ilike(pattern),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    orgs = list(
        db.scalars(
            base.order_by(Organisation.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    mc, jc, ajc, oe = _bulk_org_stats(db, [org.id for org in orgs])
    return PaginatedResponse.build(
        items=[
            _to_admin_org_response(
                org,
                member_count=mc.get(org.id, 0),
                job_count=jc.get(org.id, 0),
                active_job_count=ajc.get(org.id, 0),
                owner_emails=oe.get(org.id, []),
            )
            for org in orgs
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_organisation_detail(db: Session, org_id: uuid.UUID) -> AdminOrganisationResponse:
    org = _get_org_or_404(db, org_id)
    mc, jc, ajc, oe = _bulk_org_stats(db, [org.id])
    return _to_admin_org_response(
        org,
        member_count=mc.get(org.id, 0),
        job_count=jc.get(org.id, 0),
        active_job_count=ajc.get(org.id, 0),
        owner_emails=oe.get(org.id, []),
    )


def verify_organisation(
    db: Session,
    org_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
    mailer: EmailSender | None = None,
) -> AdminOrganisationActionResponse:
    org = _get_org_or_404(db, org_id)
    was_already_verified = org.status == OrganisationStatus.VERIFIED
    org.status = OrganisationStatus.VERIFIED
    org.verified_at = utcnow()
    org.suspended_at = None
    org.suspension_reason = None

    if not was_already_verified:
        _notify_org_owners(db, org, status="verified", mailer=mailer)
    record_audit_log(
        db,
        action="admin.organisation_verified",
        resource_type="organisation",
        resource_id=org.id,
        user_id=actor_user_id,
        organisation_id=org.id,
        details={"was_already_verified": was_already_verified},
    )
    db.commit()
    db.refresh(org)

    detail = get_organisation_detail(db, org.id)
    return AdminOrganisationActionResponse(**detail.model_dump(), paused_jobs_count=0)


def suspend_organisation(
    db: Session,
    org_id: uuid.UUID,
    reason: str,
    *,
    actor_user_id: uuid.UUID | None = None,
    mailer: EmailSender | None = None,
) -> AdminOrganisationActionResponse:
    org = _get_org_or_404(db, org_id)
    org.status = OrganisationStatus.SUSPENDED
    org.suspended_at = utcnow()
    org.suspension_reason = reason

    pause_result = db.execute(
        update(Job)
        .where(
            Job.organisation_id == org.id,
            Job.deleted_at.is_(None),
            Job.status == JobStatus.PUBLISHED,
        )
        .values(status=JobStatus.PAUSED)
    )
    paused_jobs_count = int(pause_result.rowcount or 0)

    _notify_org_owners(
        db,
        org,
        status="suspended",
        reason=reason,
        paused_jobs_count=paused_jobs_count,
        mailer=mailer,
    )
    record_audit_log(
        db,
        action="admin.organisation_suspended",
        resource_type="organisation",
        resource_id=org.id,
        user_id=actor_user_id,
        organisation_id=org.id,
        details={"reason": reason, "paused_jobs_count": paused_jobs_count},
    )
    db.commit()
    db.refresh(org)

    detail = get_organisation_detail(db, org.id)
    return AdminOrganisationActionResponse(
        **detail.model_dump(),
        paused_jobs_count=paused_jobs_count,
    )
