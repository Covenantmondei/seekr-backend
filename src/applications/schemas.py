import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from applicants.schemas import (
    ApplicantSkillResponse,
    CertificationResponse,
    EducationResponse,
    ResumeResponse,
    WorkExperienceResponse,
)
from applications.models import ApplicationStatus
from jobs.models import EmploymentType, JobStatus


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "resume_id": "1d4c9a11-7a99-4a1a-b2d1-6f3e8c0b4a22",
                "cover_letter": "Excited to contribute to your backend engineering team.",
                "ai_consent": True,
            }
        }
    )

    resume_id: uuid.UUID
    cover_letter: str | None = Field(default=None, max_length=10000)
    ai_consent: bool = False


class ApplicationActionRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"reason": "Strong Python and FastAPI background."}}
    )

    reason: str | None = Field(default=None, max_length=2000)


class ApplicationStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "interview_pending",
                "reason": "Moving candidate to technical interview stage.",
            }
        }
    )

    status: ApplicationStatus
    reason: str | None = Field(default=None, max_length=2000)


class StageHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_status: ApplicationStatus | None
    to_status: ApplicationStatus
    changed_by_user_id: uuid.UUID | None
    reason: str | None
    created_at: datetime


class ApplicationJobSummary(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID
    organisation_name: str
    title: str
    location: str | None
    is_remote: bool
    employment_type: EmploymentType
    status: JobStatus


class ApplicantSummary(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    email: str
    phone: str | None
    headline: str | None
    location: str | None
    years_of_experience: int | None


class RecruiterApplicantDetail(ApplicantSummary):
    summary: str | None
    linkedin_url: str | None
    portfolio_url: str | None
    education: list[EducationResponse]
    work_experiences: list[WorkExperienceResponse]
    certifications: list[CertificationResponse]
    skills: list[ApplicantSkillResponse]


class ApplicationSummaryResponse(BaseModel):
    id: uuid.UUID
    status: ApplicationStatus
    ai_consent: bool
    ai_consent_at: datetime | None
    submitted_at: datetime
    withdrawn_at: datetime | None
    job: ApplicationJobSummary
    resume: ResumeResponse
    created_at: datetime
    updated_at: datetime


class ApplicationDetailResponse(ApplicationSummaryResponse):
    cover_letter: str | None
    stage_history: list[StageHistoryResponse]


class RecruiterApplicationListItem(ApplicationSummaryResponse):
    applicant: ApplicantSummary


class RecruiterApplicationDetailResponse(ApplicationDetailResponse):
    applicant: RecruiterApplicantDetail
