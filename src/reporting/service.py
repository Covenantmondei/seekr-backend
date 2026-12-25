import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from applications.models import Application, ApplicationStatus
from core.exceptions import NotFoundError
from jobs.models import Job, JobStatus
from jobs.service import close_expired_jobs
from reporting.schemas import (
    JobApplicationCount,
    JobReportBreakdown,
    OrganisationReportOverview,
)


def _zero_filled_job_statuses() -> dict[str, int]:
    return {status.value: 0 for status in JobStatus}


def _zero_filled_application_stages() -> dict[str, int]:
    return {status.value: 0 for status in ApplicationStatus}


def get_organisation_overview(
    db: Session,
    org_id: uuid.UUID,
    *,
    job_status_filter: JobStatus | None = None,
) -> OrganisationReportOverview:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    vacancies_by_status = _zero_filled_job_statuses()
    status_rows = db.execute(
        select(Job.status, func.count(Job.id))
        .where(Job.organisation_id == org_id, Job.deleted_at.is_(None))
        .group_by(Job.status)
    ).all()
    total_vacancies = 0
    for job_status, count in status_rows:
        vacancies_by_status[job_status.value] = int(count)
        total_vacancies += int(count)
    active_vacancies = vacancies_by_status.get(JobStatus.PUBLISHED.value, 0)

    job_stmt = (
        select(Job.id, Job.title, Job.status, func.count(Application.id))
        .outerjoin(Application, Application.job_id == Job.id)
        .where(Job.organisation_id == org_id, Job.deleted_at.is_(None))
    )
    if job_status_filter is not None:
        job_stmt = job_stmt.where(Job.status == job_status_filter)
    job_rows = db.execute(
        job_stmt.group_by(Job.id, Job.title, Job.status).order_by(
            func.count(Application.id).desc(), Job.created_at.desc()
        )
    ).all()
    applications_per_job = [
        JobApplicationCount(
            job_id=job_id,
            title=title,
            status=status,
            application_count=int(count),
        )
        for job_id, title, status, count in job_rows
    ]

    applicants_per_stage = _zero_filled_application_stages()
    stage_rows = db.execute(
        select(Application.status, func.count(Application.id))
        .join(Job, Job.id == Application.job_id)
        .where(Job.organisation_id == org_id, Job.deleted_at.is_(None))
        .group_by(Application.status)
    ).all()
    total_applications = 0
    for app_status, count in stage_rows:
        applicants_per_stage[app_status.value] = int(count)
        total_applications += int(count)

    return OrganisationReportOverview(
        organisation_id=org_id,
        total_vacancies=total_vacancies,
        active_vacancies=active_vacancies,
        vacancies_by_status=vacancies_by_status,
        total_applications=total_applications,
        applications_per_job=applications_per_job,
        applicants_per_stage=applicants_per_stage,
    )


def get_job_report(
    db: Session,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
) -> JobReportBreakdown:
    if close_expired_jobs(db, organisation_id=org_id) > 0:
        db.commit()

    job = db.scalar(
        select(Job).where(
            Job.id == job_id,
            Job.organisation_id == org_id,
            Job.deleted_at.is_(None),
        )
    )
    if job is None:
        raise NotFoundError("Job not found.", code="JOB_NOT_FOUND")

    applicants_per_stage = _zero_filled_application_stages()
    stage_rows = db.execute(
        select(Application.status, func.count(Application.id))
        .where(Application.job_id == job.id)
        .group_by(Application.status)
    ).all()
    total_applications = 0
    for app_status, count in stage_rows:
        applicants_per_stage[app_status.value] = int(count)
        total_applications += int(count)

    return JobReportBreakdown(
        organisation_id=org_id,
        job_id=job.id,
        title=job.title,
        status=job.status,
        total_applications=total_applications,
        applicants_per_stage=applicants_per_stage,
    )
