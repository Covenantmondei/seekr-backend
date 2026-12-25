import uuid

from pydantic import BaseModel

from jobs.models import JobStatus


class JobApplicationCount(BaseModel):
    job_id: uuid.UUID
    title: str
    status: JobStatus
    application_count: int


class OrganisationReportOverview(BaseModel):
    organisation_id: uuid.UUID
    total_vacancies: int
    active_vacancies: int
    vacancies_by_status: dict[str, int]
    total_applications: int
    applications_per_job: list[JobApplicationCount]
    applicants_per_stage: dict[str, int]


class JobReportBreakdown(BaseModel):
    organisation_id: uuid.UUID
    job_id: uuid.UUID
    title: str
    status: JobStatus
    total_applications: int
    applicants_per_stage: dict[str, int]
