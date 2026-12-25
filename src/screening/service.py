import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from applicants.models import ApplicantProfile, Resume
from applicants.service import read_resume_bytes
from applications.models import Application, ApplicationStageHistory, ApplicationStatus
from audit.service import record_audit_log
from core.config import get_settings
from core.database import utcnow
from core.email import EmailSender, build_screening_result_email
from core.exceptions import BadRequestError, NotFoundError
from core.storage import FileStorage, get_file_storage
from jobs.models import Job, JobSkill
from notifications.models import Notification
from notifications.service import dispatch_email
from organisations.models import OrganisationMember, OrganisationRole
from screening.ai.base import (
    AIProvider,
    PermanentAIError,
    RetryableAIError,
    ScreeningPromptInput,
)
from screening.ai.gemini import get_ai_provider
from screening.extractor import CVExtractionError, extract_cv_text
from screening.models import CVEvaluation, EvaluationStatus
from screening.prompts import SYSTEM_INSTRUCTION, build_screening_prompt
from screening.schemas import CVEvaluationResponse, EvaluationOverrideRequest

logger = logging.getLogger("seekr.screening")

RECRUITER_NOTIFY_ROLES = (
    OrganisationRole.OWNER,
    OrganisationRole.ADMIN,
    OrganisationRole.RECRUITER,
)


def build_criteria_snapshot(job: Job) -> dict[str, Any]:
    required_skills: list[str] = []
    preferred_skills: list[str] = []
    for link in job.job_skills:
        if link.is_required:
            required_skills.append(link.skill.display_name)
        else:
            preferred_skills.append(link.skill.display_name)
    required_skills.sort()
    preferred_skills.sort()

    return {
        "job_title": job.title,
        "description": job.description,
        "responsibilities": job.responsibilities,
        "qualifications": job.qualifications,
        "experience_level": job.experience_level,
        "employment_type": job.employment_type.value,
        "required_skills": required_skills,
        "preferred_skills": preferred_skills,
        "screening_criteria": job.screening_criteria,
    }


def _transition_app_if_screening(
    db: Session,
    application: Application,
    *,
    to_status: ApplicationStatus,
    reason: str,
) -> None:
    if application.status not in (
        ApplicationStatus.SCREENING_PENDING,
        ApplicationStatus.SCREENING_IN_PROGRESS,
    ):
        return
    if application.status == to_status:
        return
    from_status = application.status
    application.status = to_status
    db.add(
        ApplicationStageHistory(
            application_id=application.id,
            from_status=from_status,
            to_status=to_status,
            changed_by_user_id=None,
            reason=reason,
        )
    )


def _get_recruiter_recipients(db: Session, job: Job) -> list[tuple[uuid.UUID, str, str]]:
    """Return deduplicated (user_id, email, full_name) for org recruiters & job creator."""
    members = db.scalars(
        select(OrganisationMember)
        .where(
            OrganisationMember.organisation_id == job.organisation_id,
            OrganisationMember.is_active.is_(True),
            OrganisationMember.role.in_(RECRUITER_NOTIFY_ROLES),
        )
        .options(selectinload(OrganisationMember.user))
    ).all()

    seen: set[uuid.UUID] = set()
    recipients: list[tuple[uuid.UUID, str, str]] = []
    for member in members:
        user = member.user
        if user.is_active and user.deleted_at is None and user.id not in seen:
            seen.add(user.id)
            recipients.append((user.id, user.email, user.full_name))
    return recipients


def _notify_recruiters(
    db: Session,
    evaluation: CVEvaluation,
    application: Application,
    *,
    mailer: EmailSender | None = None,
) -> None:
    job = application.job
    applicant_name = application.applicant_profile.user.full_name
    recipients = _get_recruiter_recipients(db, job)
    if not recipients:
        return

    if evaluation.status == EvaluationStatus.COMPLETED:
        event_type = "cv_screening_completed"
        score_text = (
            f"{evaluation.overall_score:.1f}/100" if evaluation.overall_score is not None else "N/A"
        )
        title = f"AI screening completed: {applicant_name}"
        body = (
            f"CV screening for {applicant_name} ({job.title}) completed "
            f"with score {score_text} ({evaluation.recommendation})."
        )
    else:
        event_type = "cv_screening_failed"
        title = f"AI screening failed: {applicant_name}"
        body = (
            f"CV screening for {applicant_name} ({job.title}) failed: "
            f"{evaluation.failure_reason or 'Unknown error'}. Manual review is available."
        )

    payload = {
        "evaluation_id": str(evaluation.id),
        "application_id": str(application.id),
        "job_id": str(job.id),
        "status": evaluation.status.value,
        "overall_score": evaluation.overall_score,
        "recommendation": evaluation.recommendation,
    }

    for user_id, _email, _full_name in recipients:
        db.add(
            Notification(
                user_id=user_id,
                event_type=event_type,
                title=title,
                body=body,
                payload=payload,
            )
        )

    for _user_id, email, full_name in recipients:
        msg = build_screening_result_email(
            to=email,
            recipient_name=full_name,
            job_title=job.title,
            applicant_name=applicant_name,
            status=evaluation.status.value,
            score=evaluation.overall_score,
            recommendation=evaluation.recommendation,
            failure_reason=evaluation.failure_reason,
        )
        dispatch_email(msg, mailer=mailer)


def create_pending_evaluation(db: Session, application: Application, job: Job) -> CVEvaluation:
    settings = get_settings()
    evaluation = CVEvaluation(
        application_id=application.id,
        status=EvaluationStatus.PENDING,
        prompt_version=settings.screening_prompt_version,
        criteria_snapshot=build_criteria_snapshot(job),
    )
    db.add(evaluation)
    db.flush()
    return evaluation


def enqueue_evaluation(db: Session, evaluation_id: uuid.UUID) -> None:
    """Enqueue Celery screening task; fall back safely to manual review if queue is unavailable."""
    settings = get_settings()
    if not settings.redis_url.strip() and not settings.celery_task_always_eager:
        _mark_queue_unavailable(db, evaluation_id, "REDIS_URL is not configured.")
        return

    try:
        from screening.tasks import screen_application_cv

        async_result = screen_application_cv.delay(str(evaluation_id))
        evaluation = db.get(CVEvaluation, evaluation_id)
        if evaluation is not None:
            evaluation.celery_task_id = async_result.id
            db.commit()
    except Exception as exc:
        logger.warning(
            "Failed to enqueue screening task for evaluation=%s: %s",
            evaluation_id,
            type(exc).__name__,
        )
        _mark_queue_unavailable(
            db, evaluation_id, f"Screening queue unavailable ({type(exc).__name__})."
        )


def _mark_queue_unavailable(db: Session, evaluation_id: uuid.UUID, reason: str) -> None:
    evaluation = db.scalar(
        select(CVEvaluation)
        .where(CVEvaluation.id == evaluation_id)
        .options(
            selectinload(CVEvaluation.application)
            .selectinload(Application.job)
            .selectinload(Job.job_skills),
            selectinload(CVEvaluation.application)
            .selectinload(Application.applicant_profile)
            .selectinload(ApplicantProfile.user),
        )
    )
    if evaluation is None:
        return
    evaluation.status = EvaluationStatus.FAILED
    evaluation.failure_reason = reason
    _transition_app_if_screening(
        db,
        evaluation.application,
        to_status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
        reason="AI screening unavailable; moved to manual review",
    )
    _notify_recruiters(db, evaluation, evaluation.application, mailer=None)
    db.commit()


def _load_evaluation_for_run(db: Session, evaluation_id: uuid.UUID) -> CVEvaluation | None:
    return db.scalar(
        select(CVEvaluation)
        .where(CVEvaluation.id == evaluation_id)
        .options(
            selectinload(CVEvaluation.application).selectinload(Application.resume),
            selectinload(CVEvaluation.application)
            .selectinload(Application.job)
            .selectinload(Job.job_skills)
            .selectinload(JobSkill.skill),
            selectinload(CVEvaluation.application)
            .selectinload(Application.applicant_profile)
            .selectinload(ApplicantProfile.user),
        )
    )


def _get_or_extract_cv_text(
    db: Session,
    resume: Resume,
    storage: FileStorage,
    max_chars: int,
) -> str:
    if resume.extracted_text and resume.extracted_text.strip():
        return resume.extracted_text[:max_chars]

    data = read_resume_bytes(storage, resume)
    text = extract_cv_text(data, resume.content_type, max_chars=max_chars)
    resume.extracted_text = text
    db.flush()
    return text


def run_cv_evaluation(
    db: Session,
    evaluation_id: uuid.UUID,
    *,
    storage: FileStorage | None = None,
    ai_provider: AIProvider | None = None,
    mailer: EmailSender | None = None,
    raise_on_retryable: bool = False,
    is_final_attempt: bool = True,
) -> CVEvaluation | None:
    """Execute AI CV screening synchronously. Called by Celery worker and tests."""
    settings = get_settings()
    evaluation = _load_evaluation_for_run(db, evaluation_id)
    if evaluation is None:
        logger.warning("Evaluation %s not found; skipping.", evaluation_id)
        return None
    if evaluation.status == EvaluationStatus.COMPLETED:
        return evaluation

    application = evaluation.application
    if application.status == ApplicationStatus.WITHDRAWN:
        evaluation.status = EvaluationStatus.FAILED
        evaluation.failure_reason = "Application was withdrawn before screening completed."
        db.commit()
        return evaluation

    evaluation.status = EvaluationStatus.IN_PROGRESS
    evaluation.attempt_count += 1
    evaluation.failure_reason = None
    _transition_app_if_screening(
        db,
        application,
        to_status=ApplicationStatus.SCREENING_IN_PROGRESS,
        reason="AI CV screening in progress",
    )
    db.commit()

    active_storage = storage or get_file_storage()

    try:
        cv_text = _get_or_extract_cv_text(
            db,
            application.resume,
            active_storage,
            settings.screening_max_cv_chars,
        )
        provider = ai_provider or get_ai_provider()
        criteria_snapshot = evaluation.criteria_snapshot or build_criteria_snapshot(application.job)
        prompt_version = evaluation.prompt_version or settings.screening_prompt_version
        prompt_input = ScreeningPromptInput(
            system_instruction=SYSTEM_INSTRUCTION,
            user_prompt=build_screening_prompt(
                criteria_snapshot=criteria_snapshot,
                cv_text=cv_text,
            ),
            prompt_version=prompt_version,
        )
        result, raw_payload = provider.evaluate_cv(prompt_input)
    except RetryableAIError as exc:
        evaluation.failure_reason = str(exc)
        if raise_on_retryable and not is_final_attempt:
            evaluation.status = EvaluationStatus.PENDING
            db.commit()
            raise
        _finalize_failed_evaluation(db, evaluation, application, mailer)
        return evaluation
    except (CVExtractionError, PermanentAIError, NotFoundError) as exc:
        evaluation.failure_reason = str(exc)
        _finalize_failed_evaluation(db, evaluation, application, mailer)
        return evaluation
    except Exception as exc:
        evaluation.failure_reason = f"Unexpected screening error: {type(exc).__name__}"
        if raise_on_retryable and not is_final_attempt:
            evaluation.status = EvaluationStatus.PENDING
            db.commit()
            raise RetryableAIError(evaluation.failure_reason) from exc
        _finalize_failed_evaluation(db, evaluation, application, mailer)
        return evaluation

    evaluation.status = EvaluationStatus.COMPLETED
    evaluation.overall_score = result.overall_score
    evaluation.identified_skills = result.identified_skills
    evaluation.relevant_experience = [item.model_dump() for item in result.relevant_experience]
    evaluation.qualifications_assessment = result.qualifications_assessment
    evaluation.missing_requirements = result.missing_requirements
    evaluation.strengths = result.strengths
    evaluation.skill_gaps = result.skill_gaps
    evaluation.summary = result.summary
    evaluation.recommendation = result.recommendation.value
    evaluation.model_name = provider.model_name
    evaluation.prompt_version = prompt_version
    evaluation.criteria_snapshot = criteria_snapshot
    evaluation.raw_response = raw_payload
    evaluation.completed_at = utcnow()
    evaluation.failure_reason = None

    _transition_app_if_screening(
        db,
        application,
        to_status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
        reason="AI CV screening completed; awaiting recruiter review",
    )
    _notify_recruiters(db, evaluation, application, mailer=mailer)
    db.commit()
    db.refresh(evaluation)
    return evaluation


def _finalize_failed_evaluation(
    db: Session,
    evaluation: CVEvaluation,
    application: Application,
    mailer: EmailSender | None,
) -> None:
    evaluation.status = EvaluationStatus.FAILED
    _transition_app_if_screening(
        db,
        application,
        to_status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
        reason="AI CV screening failed; moved to manual review",
    )
    _notify_recruiters(db, evaluation, application, mailer=mailer)
    db.commit()
    db.refresh(evaluation)


# --- Org-scoped API helpers ---


def _get_org_application_or_404(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
) -> Application:
    app = db.scalar(
        select(Application)
        .join(Job, Job.id == Application.job_id)
        .where(
            Application.id == application_id,
            Job.organisation_id == org_id,
        )
        .options(
            selectinload(Application.job).selectinload(Job.job_skills).selectinload(JobSkill.skill)
        )
    )
    if app is None:
        raise NotFoundError("Application not found.", code="APPLICATION_NOT_FOUND")
    return app


def list_application_evaluations(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
) -> list[CVEvaluationResponse]:
    _get_org_application_or_404(db, org_id, application_id)
    rows = db.scalars(
        select(CVEvaluation)
        .where(CVEvaluation.application_id == application_id)
        .order_by(CVEvaluation.created_at.desc())
    ).all()
    return [CVEvaluationResponse.model_validate(row) for row in rows]


def get_application_evaluation(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    evaluation_id: uuid.UUID,
) -> CVEvaluationResponse:
    _get_org_application_or_404(db, org_id, application_id)
    row = db.scalar(
        select(CVEvaluation).where(
            CVEvaluation.id == evaluation_id,
            CVEvaluation.application_id == application_id,
        )
    )
    if row is None:
        raise NotFoundError("CV evaluation not found.", code="EVALUATION_NOT_FOUND")
    return CVEvaluationResponse.model_validate(row)


def retry_application_evaluation(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    actor_user_id: uuid.UUID,
) -> CVEvaluationResponse:
    app = _get_org_application_or_404(db, org_id, application_id)
    if not app.ai_consent:
        raise BadRequestError(
            "Applicant did not consent to AI CV screening.",
            code="AI_CONSENT_REQUIRED",
        )
    if app.status in (
        ApplicationStatus.HIRED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
    ):
        raise BadRequestError(
            f"Cannot retry screening for finalized application ('{app.status.value}').",
            code="APPLICATION_FINALIZED",
        )

    evaluation = create_pending_evaluation(db, app, app.job)
    if app.status == ApplicationStatus.AWAITING_RECRUITER_REVIEW:
        from_status = app.status
        app.status = ApplicationStatus.SCREENING_PENDING
        db.add(
            ApplicationStageHistory(
                application_id=app.id,
                from_status=from_status,
                to_status=ApplicationStatus.SCREENING_PENDING,
                changed_by_user_id=actor_user_id,
                reason="AI CV screening retry requested",
            )
        )
    record_audit_log(
        db,
        action="screening.retried",
        resource_type="cv_evaluation",
        resource_id=evaluation.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"application_id": str(app.id)},
    )
    db.commit()
    enqueue_evaluation(db, evaluation.id)
    db.refresh(evaluation)
    return CVEvaluationResponse.model_validate(evaluation)


def override_evaluation(
    db: Session,
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    evaluation_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    payload: EvaluationOverrideRequest,
) -> CVEvaluationResponse:
    _get_org_application_or_404(db, org_id, application_id)
    row = db.scalar(
        select(CVEvaluation).where(
            CVEvaluation.id == evaluation_id,
            CVEvaluation.application_id == application_id,
        )
    )
    if row is None:
        raise NotFoundError("CV evaluation not found.", code="EVALUATION_NOT_FOUND")

    row.recruiter_override_recommendation = payload.recommendation.value
    row.recruiter_override_reason = payload.reason
    row.overridden_by_user_id = actor_user_id
    row.overridden_at = utcnow()
    record_audit_log(
        db,
        action="screening.overridden",
        resource_type="cv_evaluation",
        resource_id=row.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={
            "application_id": str(application_id),
            "recommendation": payload.recommendation.value,
            "reason": payload.reason,
        },
    )
    db.commit()
    db.refresh(row)
    return CVEvaluationResponse.model_validate(row)
