import uuid

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from audit.service import record_audit_log
from core.database import ensure_utc, utcnow
from core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from core.pagination import PaginatedResponse
from jobs.models import EmploymentType, Job, JobSkill, JobStatus, Skill
from jobs.schemas import (
    JobCreateRequest,
    JobOrganisationSummary,
    JobResponse,
    JobScreeningUpdateRequest,
    JobUpdateRequest,
    PublicJobResponse,
    SkillResponse,
)
from organisations.models import Organisation, OrganisationStatus


def _normalize_skill(raw: str) -> tuple[str, str] | None:
    display = " ".join(raw.strip().split())
    if not display:
        return None
    return display.lower(), display


def _sync_job_skills(
    db: Session,
    job: Job,
    *,
    required_skills: list[str],
    preferred_skills: list[str],
) -> None:
    desired: dict[str, tuple[str, bool]] = {}
    for raw in preferred_skills:
        parsed = _normalize_skill(raw)
        if parsed:
            norm, display = parsed
            desired[norm] = (display, False)
    for raw in required_skills:
        parsed = _normalize_skill(raw)
        if parsed:
            norm, display = parsed
            # Required takes precedence if listed in both.
            desired[norm] = (display, True)

    db.execute(delete(JobSkill).where(JobSkill.job_id == job.id))
    db.flush()

    if not desired:
        return

    existing_skills = {
        skill.name: skill
        for skill in db.scalars(select(Skill).where(Skill.name.in_(list(desired.keys())))).all()
    }

    for norm_name, (display_name, is_required) in desired.items():
        skill = existing_skills.get(norm_name)
        if skill is None:
            skill = Skill(name=norm_name, display_name=display_name)
            db.add(skill)
            db.flush()
            existing_skills[norm_name] = skill
        db.add(JobSkill(job_id=job.id, skill_id=skill.id, is_required=is_required))


def _load_job_with_relations(db: Session, job_id: uuid.UUID, org_id: uuid.UUID) -> Job:
    job = db.scalar(
        select(Job)
        .where(
            Job.id == job_id,
            Job.organisation_id == org_id,
            Job.deleted_at.is_(None),
        )
        .options(
            selectinload(Job.organisation),
            selectinload(Job.job_skills).selectinload(JobSkill.skill),
        )
    )
    if job is None:
        raise NotFoundError("Job not found.", code="JOB_NOT_FOUND")
    return job


def _split_job_skills(job: Job) -> tuple[list[SkillResponse], list[SkillResponse]]:
    required: list[SkillResponse] = []
    preferred: list[SkillResponse] = []
    for link in job.job_skills:
        item = SkillResponse.model_validate(link.skill)
        if link.is_required:
            required.append(item)
        else:
            preferred.append(item)
    required.sort(key=lambda s: s.name)
    preferred.sort(key=lambda s: s.name)
    return required, preferred


def _to_org_summary(org: Organisation) -> JobOrganisationSummary:
    return JobOrganisationSummary(
        id=org.id,
        name=org.name,
        slug=org.slug,
        location=org.location,
        logo_url=org.logo_url,
    )


def _to_job_response(job: Job) -> JobResponse:
    required, preferred = _split_job_skills(job)
    return JobResponse(
        id=job.id,
        organisation_id=job.organisation_id,
        organisation=_to_org_summary(job.organisation),
        created_by_user_id=job.created_by_user_id,
        title=job.title,
        description=job.description,
        responsibilities=job.responsibilities,
        qualifications=job.qualifications,
        experience_level=job.experience_level,
        employment_type=job.employment_type,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        location=job.location,
        is_remote=job.is_remote,
        application_deadline=job.application_deadline,
        status=job.status,
        published_at=job.published_at,
        closed_at=job.closed_at,
        ai_screening_enabled=job.ai_screening_enabled,
        screening_criteria=job.screening_criteria,
        required_skills=required,
        preferred_skills=preferred,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _to_public_job_response(job: Job) -> PublicJobResponse:
    required, preferred = _split_job_skills(job)
    return PublicJobResponse(
        id=job.id,
        organisation=_to_org_summary(job.organisation),
        title=job.title,
        description=job.description,
        responsibilities=job.responsibilities,
        qualifications=job.qualifications,
        experience_level=job.experience_level,
        employment_type=job.employment_type,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        location=job.location,
        is_remote=job.is_remote,
        application_deadline=job.application_deadline,
        status=job.status,
        published_at=job.published_at,
        required_skills=required,
        preferred_skills=preferred,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def close_expired_jobs(db: Session, *, organisation_id: uuid.UUID | None = None) -> int:
    """Close any published or paused jobs whose application deadline has passed."""
    now = utcnow()
    stmt = (
        update(Job)
        .where(
            Job.deleted_at.is_(None),
            Job.status.in_([JobStatus.PUBLISHED, JobStatus.PAUSED]),
            Job.application_deadline.is_not(None),
            Job.application_deadline <= now,
        )
        .values(status=JobStatus.CLOSED, closed_at=now)
    )
    if organisation_id is not None:
        stmt = stmt.where(Job.organisation_id == organisation_id)
    result = db.execute(stmt)
    return int(result.rowcount or 0)


def create_job(
    db: Session,
    org_id: uuid.UUID,
    created_by_user_id: uuid.UUID,
    payload: JobCreateRequest,
) -> JobResponse:
    if (
        payload.application_deadline is not None
        and ensure_utc(payload.application_deadline) <= utcnow()
    ):
        raise BadRequestError(
            "Application deadline must be in the future.",
            code="DEADLINE_IN_PAST",
        )

    job = Job(
        organisation_id=org_id,
        created_by_user_id=created_by_user_id,
        title=payload.title,
        description=payload.description,
        responsibilities=payload.responsibilities,
        qualifications=payload.qualifications,
        experience_level=payload.experience_level,
        employment_type=payload.employment_type,
        salary_min=payload.salary_min,
        salary_max=payload.salary_max,
        salary_currency=payload.salary_currency,
        location=payload.location,
        is_remote=payload.is_remote,
        application_deadline=payload.application_deadline,
        status=JobStatus.DRAFT,
        ai_screening_enabled=payload.ai_screening_enabled,
        screening_criteria=(
            payload.screening_criteria.model_dump() if payload.screening_criteria else None
        ),
    )
    db.add(job)
    db.flush()

    _sync_job_skills(
        db,
        job,
        required_skills=payload.required_skills,
        preferred_skills=payload.preferred_skills,
    )
    db.commit()
    return _to_job_response(_load_job_with_relations(db, job.id, org_id))


def list_org_jobs(
    db: Session,
    org_id: uuid.UUID,
    *,
    status_filter: JobStatus | None = None,
    employment_type: EmploymentType | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[JobResponse]:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    base = select(Job).where(Job.organisation_id == org_id, Job.deleted_at.is_(None))
    if status_filter is not None:
        base = base.where(Job.status == status_filter)
    if employment_type is not None:
        base = base.where(Job.employment_type == employment_type)
    if q:
        pattern = f"%{q.strip()}%"
        base = base.where(or_(Job.title.ilike(pattern), Job.description.ilike(pattern)))

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    jobs = db.scalars(
        base.options(
            selectinload(Job.organisation),
            selectinload(Job.job_skills).selectinload(JobSkill.skill),
        )
        .order_by(Job.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[_to_job_response(job) for job in jobs],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_org_job(db: Session, org_id: uuid.UUID, job_id: uuid.UUID) -> JobResponse:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def update_job(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    payload: JobUpdateRequest,
) -> JobResponse:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    job = _load_job_with_relations(db, job_id, org_id)
    updates = payload.model_dump(exclude_unset=True)

    required_skills_update = updates.pop("required_skills", None)
    preferred_skills_update = updates.pop("preferred_skills", None)
    criteria_update = updates.pop("screening_criteria", None)

    new_salary_min = updates.get("salary_min", job.salary_min)
    new_salary_max = updates.get("salary_max", job.salary_max)
    if (
        new_salary_min is not None
        and new_salary_max is not None
        and new_salary_min > new_salary_max
    ):
        raise BadRequestError(
            "salary_min cannot be greater than salary_max.",
            code="INVALID_SALARY_RANGE",
        )

    if (
        "application_deadline" in updates
        and updates["application_deadline"] is not None
        and ensure_utc(updates["application_deadline"]) <= utcnow()
    ):
        raise BadRequestError(
            "Application deadline must be in the future.",
            code="DEADLINE_IN_PAST",
        )

    for field, value in updates.items():
        setattr(job, field, value)

    if "screening_criteria" in payload.model_fields_set:
        job.screening_criteria = criteria_update

    if required_skills_update is not None or preferred_skills_update is not None:
        existing_req = [link.skill.display_name for link in job.job_skills if link.is_required]
        existing_pref = [link.skill.display_name for link in job.job_skills if not link.is_required]
        _sync_job_skills(
            db,
            job,
            required_skills=(
                required_skills_update if required_skills_update is not None else existing_req
            ),
            preferred_skills=(
                preferred_skills_update if preferred_skills_update is not None else existing_pref
            ),
        )

    db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def delete_job(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    job = _load_job_with_relations(db, job_id, org_id)
    job.deleted_at = utcnow()
    record_audit_log(
        db,
        action="job.deleted",
        resource_type="job",
        resource_id=job.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"title": job.title},
    )
    db.commit()


def publish_job(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> JobResponse:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    job = _load_job_with_relations(db, job_id, org_id)
    if job.status not in (JobStatus.DRAFT, JobStatus.PAUSED):
        raise BadRequestError(
            f"Cannot publish a job with status '{job.status.value}'.",
            code="INVALID_JOB_TRANSITION",
        )

    if job.organisation.status == OrganisationStatus.SUSPENDED:
        raise ForbiddenError(
            "Suspended organisations cannot publish job vacancies.",
            code="ORG_SUSPENDED",
        )
    if job.organisation.status != OrganisationStatus.VERIFIED:
        raise ForbiddenError(
            "Organisation must be verified before publishing job vacancies.",
            code="ORG_NOT_VERIFIED",
        )

    now = utcnow()
    if job.application_deadline is not None and ensure_utc(job.application_deadline) <= now:
        raise BadRequestError(
            "Cannot publish a job whose application deadline has passed.",
            code="DEADLINE_IN_PAST",
        )

    job.status = JobStatus.PUBLISHED
    job.published_at = job.published_at or now
    record_audit_log(
        db,
        action="job.published",
        resource_type="job",
        resource_id=job.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"title": job.title},
    )
    db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def pause_job(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> JobResponse:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    job = _load_job_with_relations(db, job_id, org_id)
    if job.status != JobStatus.PUBLISHED:
        raise BadRequestError(
            f"Only published jobs can be paused (current status: '{job.status.value}').",
            code="INVALID_JOB_TRANSITION",
        )

    job.status = JobStatus.PAUSED
    record_audit_log(
        db,
        action="job.paused",
        resource_type="job",
        resource_id=job.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"title": job.title},
    )
    db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def close_job(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> JobResponse:
    job = _load_job_with_relations(db, job_id, org_id)
    if job.status == JobStatus.CLOSED:
        raise BadRequestError("Job is already closed.", code="INVALID_JOB_TRANSITION")

    job.status = JobStatus.CLOSED
    job.closed_at = utcnow()
    record_audit_log(
        db,
        action="job.closed",
        resource_type="job",
        resource_id=job.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"title": job.title},
    )
    db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def update_screening_config(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    payload: JobScreeningUpdateRequest,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> JobResponse:
    job = _load_job_with_relations(db, job_id, org_id)
    job.ai_screening_enabled = payload.ai_screening_enabled
    job.screening_criteria = (
        payload.screening_criteria.model_dump() if payload.screening_criteria else None
    )
    record_audit_log(
        db,
        action="job.screening_updated",
        resource_type="job",
        resource_id=job.id,
        user_id=actor_user_id,
        organisation_id=org_id,
        details={"ai_screening_enabled": payload.ai_screening_enabled},
    )
    db.commit()
    return _to_job_response(_load_job_with_relations(db, job_id, org_id))


def list_public_jobs(
    db: Session,
    *,
    q: str | None = None,
    location: str | None = None,
    is_remote: bool | None = None,
    employment_type: EmploymentType | None = None,
    skills: list[str] | None = None,
    organisation_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[PublicJobResponse]:
    if close_expired_jobs(db) > 0:
        db.commit()

    now = utcnow()
    base = (
        select(Job)
        .join(Organisation, Organisation.id == Job.organisation_id)
        .where(
            Job.deleted_at.is_(None),
            Job.status == JobStatus.PUBLISHED,
            Organisation.deleted_at.is_(None),
            Organisation.status == OrganisationStatus.VERIFIED,
            or_(Job.application_deadline.is_(None), Job.application_deadline > now),
        )
    )

    if q:
        pattern = f"%{q.strip()}%"
        base = base.where(
            or_(
                Job.title.ilike(pattern),
                Job.description.ilike(pattern),
                Organisation.name.ilike(pattern),
            )
        )
    if location:
        base = base.where(Job.location.ilike(f"%{location.strip()}%"))
    if is_remote is not None:
        base = base.where(Job.is_remote.is_(is_remote))
    if employment_type is not None:
        base = base.where(Job.employment_type == employment_type)
    if organisation_id is not None:
        base = base.where(Job.organisation_id == organisation_id)
    if skills:
        normalized_skills = [
            parsed[0] for raw in skills if (parsed := _normalize_skill(raw)) is not None
        ]
        if normalized_skills:
            matching_job_ids = (
                select(JobSkill.job_id)
                .join(Skill, Skill.id == JobSkill.skill_id)
                .where(Skill.name.in_(normalized_skills))
            )
            base = base.where(Job.id.in_(matching_job_ids))

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    jobs = db.scalars(
        base.options(
            selectinload(Job.organisation),
            selectinload(Job.job_skills).selectinload(JobSkill.skill),
        )
        .order_by(Job.published_at.desc(), Job.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[_to_public_job_response(job) for job in jobs],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_public_job(db: Session, job_id: uuid.UUID) -> PublicJobResponse:
    if close_expired_jobs(db) > 0:
        db.commit()

    now = utcnow()
    job = db.scalar(
        select(Job)
        .join(Organisation, Organisation.id == Job.organisation_id)
        .where(
            Job.id == job_id,
            Job.deleted_at.is_(None),
            Job.status == JobStatus.PUBLISHED,
            Organisation.deleted_at.is_(None),
            Organisation.status == OrganisationStatus.VERIFIED,
            or_(Job.application_deadline.is_(None), Job.application_deadline > now),
        )
        .options(
            selectinload(Job.organisation),
            selectinload(Job.job_skills).selectinload(JobSkill.skill),
        )
    )
    if job is None:
        raise NotFoundError("Job not found.", code="JOB_NOT_FOUND")
    return _to_public_job_response(job)


def list_skills(db: Session, *, q: str | None = None, limit: int = 20) -> list[SkillResponse]:
    stmt = select(Skill)
    if q:
        stmt = stmt.where(Skill.name.ilike(f"%{q.strip().lower()}%"))
    skills = db.scalars(stmt.order_by(Skill.name.asc()).limit(limit)).all()
    return [SkillResponse.model_validate(skill) for skill in skills]
