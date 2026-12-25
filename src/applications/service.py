import uuid
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from accounts.models import User
from applicants.models import ApplicantProfile, ApplicantSkill, Resume
from applicants.service import to_resume_response, to_skill_responses
from applications.models import Application, ApplicationStageHistory, ApplicationStatus
from applications.schemas import (
    ApplicantSummary,
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationJobSummary,
    ApplicationSummaryResponse,
    RecruiterApplicantDetail,
    RecruiterApplicationDetailResponse,
    RecruiterApplicationListItem,
    StageHistoryResponse,
)
from audit.service import record_audit_log
from core.database import ensure_utc, utcnow
from core.email import EmailSender, build_application_status_email
from core.exceptions import BadRequestError, ConflictError, NotFoundError
from core.pagination import PaginatedResponse
from jobs.models import Job, JobSkill, JobStatus
from jobs.service import close_expired_jobs
from notifications.service import create_notification_records, dispatch_email
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)
from screening.service import create_pending_evaluation, enqueue_evaluation

FINAL_STATUSES: frozenset[ApplicationStatus] = frozenset(
    {
        ApplicationStatus.HIRED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
    }
)

ALLOWED_STATUS_TRANSITIONS: dict[ApplicationStatus, frozenset[ApplicationStatus]] = {
    ApplicationStatus.SUBMITTED: frozenset(
        {
            ApplicationStatus.SCREENING_PENDING,
            ApplicationStatus.AWAITING_RECRUITER_REVIEW,
        }
    ),
    ApplicationStatus.SCREENING_PENDING: frozenset(
        {
            ApplicationStatus.SCREENING_IN_PROGRESS,
            ApplicationStatus.AWAITING_RECRUITER_REVIEW,
            ApplicationStatus.SHORTLISTED,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.SCREENING_IN_PROGRESS: frozenset(
        {
            ApplicationStatus.AWAITING_RECRUITER_REVIEW,
            ApplicationStatus.SHORTLISTED,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.AWAITING_RECRUITER_REVIEW: frozenset(
        {
            ApplicationStatus.SHORTLISTED,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.SHORTLISTED: frozenset(
        {
            ApplicationStatus.INTERVIEW_PENDING,
            ApplicationStatus.INTERVIEW_SCHEDULED,
            ApplicationStatus.HIRED,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.INTERVIEW_PENDING: frozenset(
        {
            ApplicationStatus.INTERVIEW_SCHEDULED,
            ApplicationStatus.SHORTLISTED,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.INTERVIEW_SCHEDULED: frozenset(
        {
            ApplicationStatus.INTERVIEW_COMPLETED,
            ApplicationStatus.INTERVIEW_PENDING,
            ApplicationStatus.REJECTED,
        }
    ),
    ApplicationStatus.INTERVIEW_COMPLETED: frozenset(
        {
            ApplicationStatus.HIRED,
            ApplicationStatus.REJECTED,
            ApplicationStatus.INTERVIEW_SCHEDULED,
        }
    ),
    ApplicationStatus.HIRED: frozenset(),
    ApplicationStatus.REJECTED: frozenset(),
    ApplicationStatus.WITHDRAWN: frozenset(),
}


def _to_job_summary(job: Job) -> ApplicationJobSummary:
    return ApplicationJobSummary(
        id=job.id,
        organisation_id=job.organisation_id,
        organisation_name=job.organisation.name,
        title=job.title,
        location=job.location,
        is_remote=job.is_remote,
        employment_type=job.employment_type,
        status=job.status,
    )


def _to_applicant_summary(profile: ApplicantProfile) -> ApplicantSummary:
    return ApplicantSummary(
        id=profile.id,
        user_id=profile.user_id,
        full_name=profile.user.full_name,
        email=profile.user.email,
        phone=profile.user.phone,
        headline=profile.headline,
        location=profile.location,
        years_of_experience=profile.years_of_experience,
    )


def _to_recruiter_applicant_detail(profile: ApplicantProfile) -> RecruiterApplicantDetail:
    return RecruiterApplicantDetail(
        id=profile.id,
        user_id=profile.user_id,
        full_name=profile.user.full_name,
        email=profile.user.email,
        phone=profile.user.phone,
        headline=profile.headline,
        location=profile.location,
        years_of_experience=profile.years_of_experience,
        summary=profile.summary,
        linkedin_url=profile.linkedin_url,
        portfolio_url=profile.portfolio_url,
        education=list(profile.education),
        work_experiences=list(profile.work_experiences),
        certifications=list(profile.certifications),
        skills=to_skill_responses(profile),
    )


def _to_history_responses(app: Application) -> list[StageHistoryResponse]:
    ordered = sorted(app.stage_history, key=lambda h: h.created_at)
    return [StageHistoryResponse.model_validate(h) for h in ordered]


def _to_application_detail(app: Application) -> ApplicationDetailResponse:
    return ApplicationDetailResponse(
        id=app.id,
        status=app.status,
        ai_consent=app.ai_consent,
        ai_consent_at=app.ai_consent_at,
        submitted_at=app.submitted_at,
        withdrawn_at=app.withdrawn_at,
        cover_letter=app.cover_letter,
        job=_to_job_summary(app.job),
        resume=to_resume_response(app.resume),
        stage_history=_to_history_responses(app),
        created_at=app.created_at,
        updated_at=app.updated_at,
    )


def _to_recruiter_detail(app: Application) -> RecruiterApplicationDetailResponse:
    return RecruiterApplicationDetailResponse(
        id=app.id,
        status=app.status,
        ai_consent=app.ai_consent,
        ai_consent_at=app.ai_consent_at,
        submitted_at=app.submitted_at,
        withdrawn_at=app.withdrawn_at,
        cover_letter=app.cover_letter,
        job=_to_job_summary(app.job),
        resume=to_resume_response(app.resume),
        applicant=_to_recruiter_applicant_detail(app.applicant_profile),
        stage_history=_to_history_responses(app),
        created_at=app.created_at,
        updated_at=app.updated_at,
    )


def record_stage_transition(
    db: Session,
    application: Application,
    *,
    to_status: ApplicationStatus,
    changed_by_user_id: uuid.UUID | None,
    reason: str | None = None,
) -> None:
    if application.status in FINAL_STATUSES:
        raise BadRequestError(
            f"Application is already finalized with status '{application.status.value}'.",
            code="APPLICATION_FINALIZED",
        )
    allowed = ALLOWED_STATUS_TRANSITIONS.get(application.status, frozenset())
    if to_status not in allowed:
        raise BadRequestError(
            f"Invalid status transition from '{application.status.value}' to '{to_status.value}'.",
            code="INVALID_STATUS_TRANSITION",
        )

    from_status = application.status
    application.status = to_status
    db.add(
        ApplicationStageHistory(
            application_id=application.id,
            from_status=from_status,
            to_status=to_status,
            changed_by_user_id=changed_by_user_id,
            reason=reason,
        )
    )


def _notify_application_submitted(
    db: Session,
    application: Application,
    profile: ApplicantProfile,
    job: Job,
    *,
    mailer: EmailSender | None = None,
) -> None:
    applicant_user = db.get(User, profile.user_id)
    org_name = job.organisation.name
    payload = {
        "application_id": str(application.id),
        "job_id": str(job.id),
        "organisation_id": str(job.organisation_id),
        "status": application.status.value,
    }
    if applicant_user is not None:
        create_notification_records(
            db,
            [applicant_user.id],
            event_type="application_submitted",
            title=f"Application submitted: {job.title}",
            body=f"Your application for {job.title} at {org_name} has been received.",
            payload=payload,
        )
        dispatch_email(
            build_application_status_email(
                to=applicant_user.email,
                recipient_name=applicant_user.full_name,
                job_title=job.title,
                organisation_name=org_name,
                event_type="application_submitted",
            ),
            mailer=mailer,
        )

    recruiter_members = db.scalars(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id == job.organisation_id,
            OrganisationMember.is_active.is_(True),
            OrganisationMember.role.in_(
                (OrganisationRole.OWNER, OrganisationRole.ADMIN, OrganisationRole.RECRUITER)
            ),
        )
        .options(selectinload(OrganisationMember.user))
    ).all()
    recruiter_users = [
        m.user for m in recruiter_members if m.user.is_active and m.user.deleted_at is None
    ]
    if recruiter_users:
        create_notification_records(
            db,
            [u.id for u in recruiter_users],
            event_type="new_application_received",
            title=f"New application: {job.title}",
            body=f"A new candidate applied for {job.title}.",
            payload=payload,
        )
        for user in recruiter_users:
            dispatch_email(
                build_application_status_email(
                    to=user.email,
                    recipient_name=user.full_name,
                    job_title=job.title,
                    organisation_name=org_name,
                    event_type="new_application_received",
                ),
                mailer=mailer,
            )


def _notify_applicant_status_change(
    db: Session,
    app: Application,
    *,
    to_status: ApplicationStatus,
    reason: str | None = None,
    mailer: EmailSender | None = None,
) -> None:
    if to_status in (ApplicationStatus.SCREENING_PENDING, ApplicationStatus.SCREENING_IN_PROGRESS):
        return
    applicant_user = db.get(User, app.applicant_profile.user_id)
    if applicant_user is None:
        return

    job = app.job
    org_name = job.organisation.name
    if to_status == ApplicationStatus.SHORTLISTED:
        event_type = "application_shortlisted"
        title = f"Application shortlisted: {job.title}"
        body = f"Your application for {job.title} at {org_name} has been shortlisted."
    elif to_status == ApplicationStatus.REJECTED:
        event_type = "application_rejected"
        title = f"Application update: {job.title}"
        body = f"Your application for {job.title} at {org_name} was not selected to move forward."
    else:
        status_label = to_status.value.replace("_", " ").title()
        event_type = "application_status_changed"
        title = f"Application status updated: {job.title}"
        body = f"Your application status for {job.title} at {org_name} is now {status_label}."

    create_notification_records(
        db,
        [applicant_user.id],
        event_type=event_type,
        title=title,
        body=body,
        payload={
            "application_id": str(app.id),
            "job_id": str(job.id),
            "organisation_id": str(job.organisation_id),
            "status": to_status.value,
        },
    )
    dispatch_email(
        build_application_status_email(
            to=applicant_user.email,
            recipient_name=applicant_user.full_name,
            job_title=job.title,
            organisation_name=org_name,
            event_type=event_type,
            new_status=to_status.value,
            reason=reason,
        ),
        mailer=mailer,
    )


def submit_application(
    db: Session,
    profile: ApplicantProfile,
    job_id: uuid.UUID,
    payload: ApplicationCreateRequest,
    *,
    mailer: EmailSender | None = None,
) -> ApplicationDetailResponse:
    if close_expired_jobs(db) > 0:
        db.commit()

    job = db.scalar(
        select(Job)
        .join(Organisation, Organisation.id == Job.organisation_id)
        .where(
            Job.id == job_id,
            Job.deleted_at.is_(None),
            Organisation.deleted_at.is_(None),
            Organisation.status == OrganisationStatus.VERIFIED,
        )
        .options(
            selectinload(Job.organisation),
            selectinload(Job.job_skills).selectinload(JobSkill.skill),
        )
    )
    if job is None:
        raise NotFoundError("Job not found.", code="JOB_NOT_FOUND")

    now = utcnow()
    if job.status != JobStatus.PUBLISHED or (
        job.application_deadline is not None and ensure_utc(job.application_deadline) <= now
    ):
        raise BadRequestError("This job is not accepting applications.", code="JOB_NOT_OPEN")

    resume = db.scalar(
        select(Resume).where(
            Resume.id == payload.resume_id,
            Resume.applicant_profile_id == profile.id,
            Resume.deleted_at.is_(None),
        )
    )
    if resume is None:
        raise NotFoundError("Selected CV was not found.", code="RESUME_NOT_FOUND")

    existing = db.scalar(
        select(Application.id).where(
            Application.job_id == job.id,
            Application.applicant_profile_id == profile.id,
        )
    )
    if existing is not None:
        raise ConflictError(
            "You have already applied for this job.",
            code="ALREADY_APPLIED",
        )

    application = Application(
        job_id=job.id,
        applicant_profile_id=profile.id,
        resume_id=resume.id,
        status=ApplicationStatus.SUBMITTED,
        cover_letter=payload.cover_letter,
        ai_consent=payload.ai_consent,
        ai_consent_at=now if payload.ai_consent else None,
        submitted_at=now,
    )
    db.add(application)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "You have already applied for this job.",
            code="ALREADY_APPLIED",
        ) from exc

    db.add(
        ApplicationStageHistory(
            application_id=application.id,
            from_status=None,
            to_status=ApplicationStatus.SUBMITTED,
            changed_by_user_id=profile.user_id,
            reason="Application submitted",
        )
    )

    if job.ai_screening_enabled and payload.ai_consent:
        next_status = ApplicationStatus.SCREENING_PENDING
        next_reason = "Queued for AI CV screening"
    elif not job.ai_screening_enabled:
        next_status = ApplicationStatus.AWAITING_RECRUITER_REVIEW
        next_reason = "AI screening disabled for this job"
    else:
        next_status = ApplicationStatus.AWAITING_RECRUITER_REVIEW
        next_reason = "Applicant declined AI screening"

    record_stage_transition(
        db,
        application,
        to_status=next_status,
        changed_by_user_id=None,
        reason=next_reason,
    )
    pending_eval_id: uuid.UUID | None = None
    if next_status == ApplicationStatus.SCREENING_PENDING:
        pending_eval = create_pending_evaluation(db, application, job)
        pending_eval_id = pending_eval.id

    _notify_application_submitted(db, application, profile, job, mailer=mailer)
    db.commit()
    if pending_eval_id is not None:
        enqueue_evaluation(db, pending_eval_id)

    return get_applicant_application(db, profile.id, application.id)


def list_applicant_applications(
    db: Session,
    profile_id: uuid.UUID,
    *,
    status_filter: ApplicationStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[ApplicationSummaryResponse]:
    base = select(Application).where(Application.applicant_profile_id == profile_id)
    if status_filter is not None:
        base = base.where(Application.status == status_filter)

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    apps = db.scalars(
        base.options(
            selectinload(Application.job).selectinload(Job.organisation),
            selectinload(Application.resume),
        )
        .order_by(Application.submitted_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[
            ApplicationSummaryResponse(
                id=app.id,
                status=app.status,
                ai_consent=app.ai_consent,
                ai_consent_at=app.ai_consent_at,
                submitted_at=app.submitted_at,
                withdrawn_at=app.withdrawn_at,
                job=_to_job_summary(app.job),
                resume=to_resume_response(app.resume),
                created_at=app.created_at,
                updated_at=app.updated_at,
            )
            for app in apps
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_applicant_application(
    db: Session,
    profile_id: uuid.UUID,
    application_id: uuid.UUID,
) -> ApplicationDetailResponse:
    app = db.scalar(
        select(Application)
        .where(
            Application.id == application_id,
            Application.applicant_profile_id == profile_id,
        )
        .options(
            selectinload(Application.job).selectinload(Job.organisation),
            selectinload(Application.resume),
            selectinload(Application.stage_history),
        )
    )
    if app is None:
        raise NotFoundError("Application not found.", code="APPLICATION_NOT_FOUND")
    return _to_application_detail(app)


def withdraw_application(
    db: Session,
    profile: ApplicantProfile,
    application_id: uuid.UUID,
    reason: str | None = None,
) -> ApplicationDetailResponse:
    app = db.scalar(
        select(Application).where(
            Application.id == application_id,
            Application.applicant_profile_id == profile.id,
        )
    )
    if app is None:
        raise NotFoundError("Application not found.", code="APPLICATION_NOT_FOUND")

    if app.status in FINAL_STATUSES:
        raise BadRequestError(
            f"Cannot withdraw an application with status '{app.status.value}'.",
            code="APPLICATION_FINALIZED",
        )

    from_status = app.status
    now = utcnow()
    app.status = ApplicationStatus.WITHDRAWN
    app.withdrawn_at = now
    db.add(
        ApplicationStageHistory(
            application_id=app.id,
            from_status=from_status,
            to_status=ApplicationStatus.WITHDRAWN,
            changed_by_user_id=profile.user_id,
            reason=reason or "Withdrawn by applicant",
        )
    )
    record_audit_log(
        db,
        action="application.withdrawn",
        resource_type="application",
        resource_id=app.id,
        user_id=profile.user_id,
        details={"from_status": from_status.value, "reason": reason},
    )
    db.commit()
    return get_applicant_application(db, profile.id, app.id)


# --- Recruiter / Organisation views ---


def _load_org_application_or_404(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    *,
    with_full_profile: bool = False,
) -> Application:
    stmt = (
        select(Application)
        .join(Job, Job.id == Application.job_id)
        .where(
            Application.id == application_id,
            Job.organisation_id == org_id,
        )
    )
    options = [
        selectinload(Application.job).selectinload(Job.organisation),
        selectinload(Application.resume),
        selectinload(Application.stage_history),
    ]
    if with_full_profile:
        options.extend(
            [
                selectinload(Application.applicant_profile).selectinload(ApplicantProfile.user),
                selectinload(Application.applicant_profile).selectinload(
                    ApplicantProfile.education
                ),
                selectinload(Application.applicant_profile).selectinload(
                    ApplicantProfile.work_experiences
                ),
                selectinload(Application.applicant_profile).selectinload(
                    ApplicantProfile.certifications
                ),
                selectinload(Application.applicant_profile)
                .selectinload(ApplicantProfile.applicant_skills)
                .selectinload(ApplicantSkill.skill),
            ]
        )
    app = db.scalar(stmt.options(*options))
    if app is None:
        raise NotFoundError("Application not found.", code="APPLICATION_NOT_FOUND")
    return app


def list_org_applications(
    db: Session,
    org_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    statuses: list[ApplicationStatus] | None = None,
    q: str | None = None,
    ai_consent: bool | None = None,
    submitted_from: datetime | None = None,
    submitted_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[RecruiterApplicationListItem]:
    base = (
        select(Application)
        .join(Job, Job.id == Application.job_id)
        .join(ApplicantProfile, ApplicantProfile.id == Application.applicant_profile_id)
        .join(User, User.id == ApplicantProfile.user_id)
        .where(Job.organisation_id == org_id)
    )

    if job_id is not None:
        base = base.where(Application.job_id == job_id)
    if statuses:
        base = base.where(Application.status.in_(statuses))
    if ai_consent is not None:
        base = base.where(Application.ai_consent.is_(ai_consent))
    if submitted_from is not None:
        base = base.where(Application.submitted_at >= submitted_from)
    if submitted_to is not None:
        base = base.where(Application.submitted_at <= submitted_to)
    if q:
        pattern = f"%{q.strip()}%"
        base = base.where(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
                Job.title.ilike(pattern),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    apps = db.scalars(
        base.options(
            selectinload(Application.job).selectinload(Job.organisation),
            selectinload(Application.resume),
            selectinload(Application.applicant_profile).selectinload(ApplicantProfile.user),
        )
        .order_by(Application.submitted_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[
            RecruiterApplicationListItem(
                id=app.id,
                status=app.status,
                ai_consent=app.ai_consent,
                ai_consent_at=app.ai_consent_at,
                submitted_at=app.submitted_at,
                withdrawn_at=app.withdrawn_at,
                job=_to_job_summary(app.job),
                resume=to_resume_response(app.resume),
                applicant=_to_applicant_summary(app.applicant_profile),
                created_at=app.created_at,
                updated_at=app.updated_at,
            )
            for app in apps
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_org_application(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
) -> RecruiterApplicationDetailResponse:
    app = _load_org_application_or_404(db, org_id, application_id, with_full_profile=True)
    return _to_recruiter_detail(app)


def get_org_application_resume(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
) -> Resume:
    app = _load_org_application_or_404(db, org_id, application_id)
    return app.resume


def update_org_application_status(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    *,
    to_status: ApplicationStatus,
    reason: str | None = None,
    mailer: EmailSender | None = None,
) -> RecruiterApplicationDetailResponse:
    if to_status == ApplicationStatus.WITHDRAWN:
        raise BadRequestError(
            "Only the applicant can withdraw an application.",
            code="INVALID_STATUS_TRANSITION",
        )

    app = _load_org_application_or_404(db, org_id, application_id, with_full_profile=True)
    from_status = app.status
    record_stage_transition(
        db,
        app,
        to_status=to_status,
        changed_by_user_id=actor_user_id,
        reason=reason,
    )
    _notify_applicant_status_change(db, app, to_status=to_status, reason=reason, mailer=mailer)
    if to_status == ApplicationStatus.SHORTLISTED:
        audit_action = "application.shortlisted"
    elif to_status == ApplicationStatus.REJECTED:
        audit_action = "application.rejected"
    else:
        audit_action = "application.status_changed"
    record_audit_log(
        db,
        action=audit_action,
        resource_type="application",
        resource_id=app.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={
            "from_status": from_status.value,
            "to_status": to_status.value,
            "reason": reason,
        },
    )
    db.commit()
    return get_org_application(db, org_id, application_id)
