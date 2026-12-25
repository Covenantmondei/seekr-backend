import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from applicants.models import ApplicantProfile
from applications.models import Application, ApplicationStageHistory, ApplicationStatus
from audit.service import record_audit_log
from core.database import ensure_utc, utcnow
from core.email import EmailSender, build_interview_email
from core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from core.pagination import PaginatedResponse
from integrations import google_calendar, google_oauth
from interviews.models import (
    GoogleSyncStatus,
    Interview,
    InterviewFeedback,
    InterviewInterviewer,
    InterviewStatus,
    InterviewType,
)
from interviews.schemas import (
    ApplicantInterviewResponse,
    InterviewCancelRequest,
    InterviewFeedbackCreateRequest,
    InterviewFeedbackResponse,
    InterviewInterviewerResponse,
    InterviewRescheduleRequest,
    InterviewResponse,
    InterviewScheduleRequest,
)
from jobs.models import Job
from notifications.models import Notification
from notifications.service import dispatch_email
from organisations.models import OrganisationMember, OrganisationRole

logger = logging.getLogger("seekr.interviews")

SCHEDULABLE_APPLICATION_STATUSES = frozenset(
    {
        ApplicationStatus.SHORTLISTED,
        ApplicationStatus.INTERVIEW_PENDING,
        ApplicationStatus.INTERVIEW_SCHEDULED,
        ApplicationStatus.INTERVIEW_COMPLETED,
    }
)
FINAL_APPLICATION_STATUSES = frozenset(
    {
        ApplicationStatus.HIRED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
    }
)
ACTIVE_INTERVIEW_STATUSES = (InterviewStatus.SCHEDULED, InterviewStatus.RESCHEDULED)
MANAGE_ROLES = (OrganisationRole.OWNER, OrganisationRole.ADMIN, OrganisationRole.RECRUITER)


def _to_interview_response(interview: Interview) -> InterviewResponse:
    app = interview.application
    job = app.job
    applicant_user = app.applicant_profile.user
    interviewers = [
        InterviewInterviewerResponse(
            assignment_id=assignment.id,
            member_id=assignment.member_id,
            user_id=assignment.member.user_id,
            full_name=assignment.member.user.full_name,
            email=assignment.member.user.email,
            feedback=(
                InterviewFeedbackResponse.model_validate(assignment.feedback)
                if assignment.feedback is not None
                else None
            ),
        )
        for assignment in interview.interviewers
    ]
    return InterviewResponse(
        id=interview.id,
        application_id=interview.application_id,
        job_id=job.id,
        job_title=job.title,
        applicant_name=applicant_user.full_name,
        applicant_email=applicant_user.email,
        interview_type=interview.interview_type,
        status=interview.status,
        scheduled_at=interview.scheduled_at,
        duration_minutes=interview.duration_minutes,
        location_or_link=interview.location_or_link,
        instructions=interview.instructions,
        cancellation_reason=interview.cancellation_reason,
        google_event_id=interview.google_event_id,
        google_meet_link=interview.google_meet_link,
        google_sync_status=interview.google_sync_status,
        google_sync_error=interview.google_sync_error,
        interviewers=interviewers,
        created_at=interview.created_at,
        updated_at=interview.updated_at,
    )


def _to_applicant_interview_response(interview: Interview) -> ApplicantInterviewResponse:
    job = interview.application.job
    return ApplicantInterviewResponse(
        id=interview.id,
        application_id=interview.application_id,
        job_id=job.id,
        job_title=job.title,
        organisation_name=job.organisation.name,
        interview_type=interview.interview_type,
        status=interview.status,
        scheduled_at=interview.scheduled_at,
        duration_minutes=interview.duration_minutes,
        location_or_link=interview.location_or_link,
        instructions=interview.instructions,
        cancellation_reason=interview.cancellation_reason,
        created_at=interview.created_at,
        updated_at=interview.updated_at,
    )


def _load_org_application_or_404(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
) -> Application:
    app = db.scalar(
        select(Application)
        .join(Job, Job.id == Application.job_id)
        .where(Application.id == application_id, Job.organisation_id == org_id)
        .options(
            selectinload(Application.job).selectinload(Job.organisation),
            selectinload(Application.applicant_profile).selectinload(ApplicantProfile.user),
        )
    )
    if app is None:
        raise NotFoundError("Application not found.", code="APPLICATION_NOT_FOUND")
    return app


def _load_org_interview_or_404(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
) -> Interview:
    interview = db.scalar(
        select(Interview)
        .join(Application, Application.id == Interview.application_id)
        .join(Job, Job.id == Application.job_id)
        .where(Interview.id == interview_id, Job.organisation_id == org_id)
        .options(
            selectinload(Interview.application)
            .selectinload(Application.job)
            .selectinload(Job.organisation),
            selectinload(Interview.application)
            .selectinload(Application.applicant_profile)
            .selectinload(ApplicantProfile.user),
            selectinload(Interview.interviewers)
            .selectinload(InterviewInterviewer.member)
            .selectinload(OrganisationMember.user),
            selectinload(Interview.interviewers).selectinload(InterviewInterviewer.feedback),
        )
    )
    if interview is None:
        raise NotFoundError("Interview not found.", code="INTERVIEW_NOT_FOUND")
    return interview


def _validate_org_interviewers(
    db: Session,
    org_id: uuid.UUID,
    member_ids: list[uuid.UUID],
) -> list[OrganisationMember]:
    unique_ids = list(dict.fromkeys(member_ids))
    if not unique_ids:
        return []
    members = list(
        db.scalars(
            select(OrganisationMember)
            .where(
                OrganisationMember.organisation_id == org_id,
                OrganisationMember.id.in_(unique_ids),
                OrganisationMember.is_active.is_(True),
            )
            .options(selectinload(OrganisationMember.user))
        ).all()
    )
    if len(members) != len(unique_ids):
        raise BadRequestError(
            "One or more selected interviewers are not active members of this organisation.",
            code="INVALID_INTERVIEWER",
        )
    return members


def _transition_app_status(
    db: Session,
    app: Application,
    *,
    to_status: ApplicationStatus,
    changed_by_user_id: uuid.UUID | None,
    reason: str,
) -> None:
    if app.status == to_status or app.status in FINAL_APPLICATION_STATUSES:
        return
    from_status = app.status
    app.status = to_status
    db.add(
        ApplicationStageHistory(
            application_id=app.id,
            from_status=from_status,
            to_status=to_status,
            changed_by_user_id=changed_by_user_id,
            reason=reason,
        )
    )


def _count_other_active_interviews(
    db: Session,
    application_id: uuid.UUID,
    exclude_interview_id: uuid.UUID,
) -> int:
    count = db.scalar(
        select(func.count(Interview.id)).where(
            Interview.application_id == application_id,
            Interview.id != exclude_interview_id,
            Interview.status.in_(ACTIVE_INTERVIEW_STATUSES),
        )
    )
    return int(count or 0)


def _notify_interview_participants(
    db: Session,
    interview: Interview,
    *,
    action: str,
    mailer: EmailSender | None,
) -> None:
    app = interview.application
    job = app.job
    org_name = job.organisation.name
    scheduled_iso = ensure_utc(interview.scheduled_at).isoformat()

    recipients: list[tuple[uuid.UUID, str, str]] = [
        (
            app.applicant_profile.user.id,
            app.applicant_profile.user.email,
            app.applicant_profile.user.full_name,
        )
    ]
    seen_ids = {recipients[0][0]}
    for assignment in interview.interviewers:
        u = assignment.member.user
        if u.id not in seen_ids:
            seen_ids.add(u.id)
            recipients.append((u.id, u.email, u.full_name))

    event_type = f"interview_{action}"
    title = f"Interview {action}: {job.title}"
    body = (
        f"Your {interview.interview_type.value} interview for {job.title} "
        f"at {org_name} was {action} ({scheduled_iso})."
    )
    payload = {
        "interview_id": str(interview.id),
        "application_id": str(app.id),
        "job_id": str(job.id),
        "action": action,
        "scheduled_at": scheduled_iso,
        "interview_type": interview.interview_type.value,
        "location_or_link": interview.location_or_link,
    }

    for user_id, _email, _name in recipients:
        db.add(
            Notification(
                user_id=user_id,
                event_type=event_type,
                title=title,
                body=body,
                payload=payload,
            )
        )

    for _user_id, email, name in recipients:
        msg = build_interview_email(
            to=email,
            recipient_name=name,
            action=action,
            job_title=job.title,
            organisation_name=org_name,
            interview_type=interview.interview_type.value,
            scheduled_at_iso=scheduled_iso,
            duration_minutes=interview.duration_minutes,
            location_or_link=interview.location_or_link,
            instructions=interview.instructions,
            cancellation_reason=interview.cancellation_reason,
        )
        dispatch_email(msg, mailer=mailer)


def _sync_google_create(
    db: Session,
    interview: Interview,
    *,
    actor_user_id: uuid.UUID,
    attendee_emails: list[str],
    auto_create_meet: bool,
) -> None:
    if interview.interview_type != InterviewType.VIDEO:
        interview.google_sync_status = GoogleSyncStatus.NOT_APPLICABLE
        return
    if not auto_create_meet:
        interview.google_sync_status = GoogleSyncStatus.MANUAL
        return

    try:
        creds_bundle = google_oauth.get_valid_credentials(db, actor_user_id)
    except Exception as exc:
        logger.warning(
            "Google credentials unavailable for user=%s: %s", actor_user_id, type(exc).__name__
        )
        interview.google_sync_status = GoogleSyncStatus.FAILED
        interview.google_sync_error = f"Google authentication error ({type(exc).__name__})."
        return

    if creds_bundle is None:
        interview.google_sync_status = GoogleSyncStatus.NOT_CONNECTED
        return

    credentials, calendar_id = creds_bundle
    job = interview.application.job
    applicant_name = interview.application.applicant_profile.user.full_name
    try:
        event = google_calendar.create_meet_event(
            credentials,
            calendar_id,
            summary=f"Interview: {applicant_name} — {job.title}",
            description=interview.instructions,
            scheduled_at=interview.scheduled_at,
            duration_minutes=interview.duration_minutes,
            attendee_emails=attendee_emails,
        )
    except Exception as exc:
        logger.warning("Google Calendar event create failed: %s", type(exc).__name__)
        interview.google_sync_status = GoogleSyncStatus.FAILED
        interview.google_sync_error = f"Google Calendar API error ({type(exc).__name__})."
        return

    interview.google_event_id = event.event_id
    interview.google_calendar_id = event.calendar_id
    interview.google_meet_link = event.meet_link
    interview.google_connected_by_user_id = actor_user_id
    interview.google_sync_status = GoogleSyncStatus.SYNCED
    interview.google_sync_error = None
    if event.meet_link:
        interview.location_or_link = event.meet_link


def _sync_google_update(db: Session, interview: Interview, attendee_emails: list[str]) -> None:
    if not interview.google_event_id or not interview.google_connected_by_user_id:
        return
    try:
        creds_bundle = google_oauth.get_valid_credentials(db, interview.google_connected_by_user_id)
        if creds_bundle is None:
            interview.google_sync_status = GoogleSyncStatus.NOT_CONNECTED
            interview.google_sync_error = "Connected Google account is no longer linked."
            return
        credentials, default_cal_id = creds_bundle
        calendar_id = interview.google_calendar_id or default_cal_id
        job = interview.application.job
        applicant_name = interview.application.applicant_profile.user.full_name
        event = google_calendar.update_meet_event(
            credentials,
            calendar_id,
            interview.google_event_id,
            summary=f"Interview: {applicant_name} — {job.title}",
            description=interview.instructions,
            scheduled_at=interview.scheduled_at,
            duration_minutes=interview.duration_minutes,
            attendee_emails=attendee_emails,
        )
        interview.google_sync_status = GoogleSyncStatus.SYNCED
        interview.google_sync_error = None
        if event.meet_link:
            interview.google_meet_link = event.meet_link
    except Exception as exc:
        logger.warning("Google Calendar event update failed: %s", type(exc).__name__)
        interview.google_sync_status = GoogleSyncStatus.FAILED
        interview.google_sync_error = f"Google Calendar update failed ({type(exc).__name__})."


def _sync_google_delete(db: Session, interview: Interview) -> None:
    if not interview.google_event_id or not interview.google_connected_by_user_id:
        return
    try:
        creds_bundle = google_oauth.get_valid_credentials(db, interview.google_connected_by_user_id)
        if creds_bundle is None:
            return
        credentials, default_cal_id = creds_bundle
        calendar_id = interview.google_calendar_id or default_cal_id
        google_calendar.delete_meet_event(credentials, calendar_id, interview.google_event_id)
    except Exception as exc:
        logger.warning("Google Calendar event delete failed: %s", type(exc).__name__)
        interview.google_sync_error = f"Google Calendar delete failed ({type(exc).__name__})."


def schedule_interview(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    actor: OrganisationMember,
    payload: InterviewScheduleRequest,
    *,
    mailer: EmailSender | None = None,
) -> InterviewResponse:
    if ensure_utc(payload.scheduled_at) <= utcnow():
        raise BadRequestError(
            "Interview scheduled_at must be in the future.",
            code="INVALID_INTERVIEW_TIME",
        )

    app = _load_org_application_or_404(db, org_id, application_id)
    if app.status in FINAL_APPLICATION_STATUSES:
        raise BadRequestError(
            f"Cannot schedule an interview for finalized application ('{app.status.value}').",
            code="APPLICATION_FINALIZED",
        )
    if app.status not in SCHEDULABLE_APPLICATION_STATUSES:
        raise BadRequestError(
            "Application must be shortlisted before scheduling an interview "
            f"(current status: '{app.status.value}').",
            code="INVALID_APPLICATION_STATUS",
        )

    members = _validate_org_interviewers(db, org_id, payload.interviewer_member_ids)
    interview = Interview(
        application_id=app.id,
        scheduled_by_user_id=actor.user_id,
        interview_type=payload.interview_type,
        status=InterviewStatus.SCHEDULED,
        scheduled_at=payload.scheduled_at,
        duration_minutes=payload.duration_minutes,
        location_or_link=payload.location_or_link,
        instructions=payload.instructions,
    )
    db.add(interview)
    db.flush()

    for member in members:
        db.add(InterviewInterviewer(interview_id=interview.id, member_id=member.id))
    db.flush()

    interview = _load_org_interview_or_404(db, org_id, interview.id)
    attendee_emails = [app.applicant_profile.user.email] + [m.user.email for m in members]
    _sync_google_create(
        db,
        interview,
        actor_user_id=actor.user_id,
        attendee_emails=attendee_emails,
        auto_create_meet=payload.auto_create_meet,
    )
    _transition_app_status(
        db,
        app,
        to_status=ApplicationStatus.INTERVIEW_SCHEDULED,
        changed_by_user_id=actor.user_id,
        reason="Human interview scheduled",
    )
    _notify_interview_participants(db, interview, action="scheduled", mailer=mailer)
    record_audit_log(
        db,
        action="interview.scheduled",
        resource_type="interview",
        resource_id=interview.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={
            "application_id": str(app.id),
            "interview_type": interview.interview_type.value,
            "scheduled_at": ensure_utc(interview.scheduled_at).isoformat(),
        },
    )
    db.commit()
    return _to_interview_response(_load_org_interview_or_404(db, org_id, interview.id))


def list_org_interviews(
    db: Session,
    org_id: uuid.UUID,
    actor: OrganisationMember,
    *,
    application_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    status_filter: InterviewStatus | None = None,
    interview_type: InterviewType | None = None,
    assigned_to_me: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[InterviewResponse]:
    base = (
        select(Interview)
        .join(Application, Application.id == Interview.application_id)
        .join(Job, Job.id == Application.job_id)
        .where(Job.organisation_id == org_id)
    )
    if application_id is not None:
        base = base.where(Interview.application_id == application_id)
    if job_id is not None:
        base = base.where(Application.job_id == job_id)
    if status_filter is not None:
        base = base.where(Interview.status == status_filter)
    if interview_type is not None:
        base = base.where(Interview.interview_type == interview_type)

    if actor.role not in MANAGE_ROLES or assigned_to_me:
        assigned_ids = select(InterviewInterviewer.interview_id).where(
            InterviewInterviewer.member_id == actor.id
        )
        base = base.where(Interview.id.in_(assigned_ids))

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.scalars(
        base.options(
            selectinload(Interview.application)
            .selectinload(Application.job)
            .selectinload(Job.organisation),
            selectinload(Interview.application)
            .selectinload(Application.applicant_profile)
            .selectinload(ApplicantProfile.user),
            selectinload(Interview.interviewers)
            .selectinload(InterviewInterviewer.member)
            .selectinload(OrganisationMember.user),
            selectinload(Interview.interviewers).selectinload(InterviewInterviewer.feedback),
        )
        .order_by(Interview.scheduled_at.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[_to_interview_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_org_interview(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember,
) -> InterviewResponse:
    interview = _load_org_interview_or_404(db, org_id, interview_id)
    if actor.role not in MANAGE_ROLES:
        is_assigned = any(a.member_id == actor.id for a in interview.interviewers)
        if not is_assigned:
            raise ForbiddenError(
                "You are not assigned to this interview.",
                code="INTERVIEW_ACCESS_DENIED",
            )
    return _to_interview_response(interview)


def reschedule_interview(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember,
    payload: InterviewRescheduleRequest,
    *,
    mailer: EmailSender | None = None,
) -> InterviewResponse:
    if ensure_utc(payload.scheduled_at) <= utcnow():
        raise BadRequestError(
            "Interview scheduled_at must be in the future.",
            code="INVALID_INTERVIEW_TIME",
        )

    interview = _load_org_interview_or_404(db, org_id, interview_id)
    if interview.status in (InterviewStatus.CANCELLED, InterviewStatus.COMPLETED):
        raise BadRequestError(
            f"Cannot reschedule an interview with status '{interview.status.value}'.",
            code="INVALID_INTERVIEW_STATUS",
        )

    interview.scheduled_at = payload.scheduled_at
    if payload.duration_minutes is not None:
        interview.duration_minutes = payload.duration_minutes
    if "location_or_link" in payload.model_fields_set:
        interview.location_or_link = payload.location_or_link
    if "instructions" in payload.model_fields_set:
        interview.instructions = payload.instructions

    if payload.interviewer_member_ids is not None:
        members = _validate_org_interviewers(db, org_id, payload.interviewer_member_ids)
        desired_ids = {m.id for m in members}
        current_by_member = {a.member_id: a for a in interview.interviewers}
        for member_id, assignment in list(current_by_member.items()):
            if member_id not in desired_ids and assignment.feedback is None:
                db.delete(assignment)
        for member in members:
            if member.id not in current_by_member:
                db.add(InterviewInterviewer(interview_id=interview.id, member_id=member.id))
        db.flush()
        db.expire(interview, ["interviewers"])
        interview = _load_org_interview_or_404(db, org_id, interview.id)

    interview.status = InterviewStatus.RESCHEDULED
    attendee_emails = [interview.application.applicant_profile.user.email] + [
        a.member.user.email for a in interview.interviewers
    ]
    _sync_google_update(db, interview, attendee_emails)
    _transition_app_status(
        db,
        interview.application,
        to_status=ApplicationStatus.INTERVIEW_SCHEDULED,
        changed_by_user_id=actor.user_id,
        reason="Human interview rescheduled",
    )
    _notify_interview_participants(db, interview, action="rescheduled", mailer=mailer)
    record_audit_log(
        db,
        action="interview.rescheduled",
        resource_type="interview",
        resource_id=interview.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={
            "application_id": str(interview.application_id),
            "scheduled_at": ensure_utc(interview.scheduled_at).isoformat(),
        },
    )
    db.commit()
    return _to_interview_response(_load_org_interview_or_404(db, org_id, interview.id))


def cancel_interview(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember,
    payload: InterviewCancelRequest,
    *,
    mailer: EmailSender | None = None,
) -> InterviewResponse:
    interview = _load_org_interview_or_404(db, org_id, interview_id)
    if interview.status in (InterviewStatus.CANCELLED, InterviewStatus.COMPLETED):
        raise BadRequestError(
            f"Cannot cancel an interview with status '{interview.status.value}'.",
            code="INVALID_INTERVIEW_STATUS",
        )

    interview.status = InterviewStatus.CANCELLED
    interview.cancellation_reason = payload.reason
    _sync_google_delete(db, interview)

    remaining = _count_other_active_interviews(db, interview.application_id, interview.id)
    if remaining == 0 and interview.application.status == ApplicationStatus.INTERVIEW_SCHEDULED:
        _transition_app_status(
            db,
            interview.application,
            to_status=ApplicationStatus.INTERVIEW_PENDING,
            changed_by_user_id=actor.user_id,
            reason="Active interview cancelled",
        )

    _notify_interview_participants(db, interview, action="cancelled", mailer=mailer)
    record_audit_log(
        db,
        action="interview.cancelled",
        resource_type="interview",
        resource_id=interview.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={"application_id": str(interview.application_id), "reason": payload.reason},
    )
    db.commit()
    return _to_interview_response(_load_org_interview_or_404(db, org_id, interview.id))


def update_interview_status(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember,
    new_status: InterviewStatus,
) -> InterviewResponse:
    interview = _load_org_interview_or_404(db, org_id, interview_id)
    if interview.status == InterviewStatus.CANCELLED:
        raise BadRequestError(
            "Cannot change status of a cancelled interview.",
            code="INVALID_INTERVIEW_STATUS",
        )

    interview.status = new_status
    if new_status == InterviewStatus.COMPLETED:
        remaining = _count_other_active_interviews(db, interview.application_id, interview.id)
        if remaining == 0 and interview.application.status == ApplicationStatus.INTERVIEW_SCHEDULED:
            _transition_app_status(
                db,
                interview.application,
                to_status=ApplicationStatus.INTERVIEW_COMPLETED,
                changed_by_user_id=actor.user_id,
                reason="Human interview completed",
            )
    record_audit_log(
        db,
        action="interview.status_changed",
        resource_type="interview",
        resource_id=interview.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={"status": new_status.value},
    )
    db.commit()
    return _to_interview_response(_load_org_interview_or_404(db, org_id, interview.id))


def submit_interview_feedback(
    db: Session,
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember,
    payload: InterviewFeedbackCreateRequest,
) -> InterviewFeedbackResponse:
    interview = _load_org_interview_or_404(db, org_id, interview_id)
    if interview.status == InterviewStatus.CANCELLED:
        raise BadRequestError(
            "Cannot submit feedback for a cancelled interview.",
            code="INVALID_INTERVIEW_STATUS",
        )

    assignment = db.scalar(
        select(InterviewInterviewer)
        .where(
            InterviewInterviewer.interview_id == interview.id,
            InterviewInterviewer.member_id == actor.id,
        )
        .options(selectinload(InterviewInterviewer.feedback))
    )
    if assignment is None:
        raise ForbiddenError(
            "Only interviewers assigned to this interview can submit feedback.",
            code="NOT_ASSIGNED_INTERVIEWER",
        )
    if assignment.feedback is not None:
        raise ConflictError(
            "Feedback has already been submitted for this interview and cannot be modified.",
            code="FEEDBACK_ALREADY_SUBMITTED",
        )

    feedback = InterviewFeedback(
        interview_interviewer_id=assignment.id,
        rating=payload.rating,
        recommendation=payload.recommendation,
        strengths=payload.strengths,
        concerns=payload.concerns,
        comments=payload.comments,
    )
    db.add(feedback)
    db.flush()
    record_audit_log(
        db,
        action="interview.feedback_submitted",
        resource_type="interview_feedback",
        resource_id=feedback.id,
        user_id=actor.user_id,
        organisation_id=org_id,
        details={
            "interview_id": str(interview.id),
            "rating": payload.rating,
            "recommendation": payload.recommendation.value,
        },
    )
    db.commit()
    db.refresh(feedback)
    return InterviewFeedbackResponse.model_validate(feedback)


# --- Applicant views (no internal feedback or sync errors) ---


def list_applicant_interviews(
    db: Session,
    profile_id: uuid.UUID,
    *,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[ApplicantInterviewResponse]:
    base = (
        select(Interview)
        .join(Application, Application.id == Interview.application_id)
        .where(Application.applicant_profile_id == profile_id)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = db.scalars(
        base.options(
            selectinload(Interview.application)
            .selectinload(Application.job)
            .selectinload(Job.organisation)
        )
        .order_by(Interview.scheduled_at.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PaginatedResponse.build(
        items=[_to_applicant_interview_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_applicant_interview(
    db: Session,
    profile_id: uuid.UUID,
    interview_id: uuid.UUID,
) -> ApplicantInterviewResponse:
    interview = db.scalar(
        select(Interview)
        .join(Application, Application.id == Interview.application_id)
        .where(
            Interview.id == interview_id,
            Application.applicant_profile_id == profile_id,
        )
        .options(
            selectinload(Interview.application)
            .selectinload(Application.job)
            .selectinload(Job.organisation)
        )
    )
    if interview is None:
        raise NotFoundError("Interview not found.", code="INTERVIEW_NOT_FOUND")
    return _to_applicant_interview_response(interview)
