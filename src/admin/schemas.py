import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from organisations.models import OrganisationStatus


class SuspendOrganisationRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"reason": "Repeated policy violations reported."}}
    )

    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Suspension reason must be at least 3 characters.")
        return cleaned


class AdminOrganisationResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    website: str | None
    industry: str | None
    location: str | None
    logo_url: str | None
    status: OrganisationStatus
    is_personal: bool
    verified_at: datetime | None
    suspended_at: datetime | None
    suspension_reason: str | None
    member_count: int
    job_count: int
    active_job_count: int
    owner_emails: list[str]
    created_at: datetime
    updated_at: datetime


class AdminOrganisationActionResponse(AdminOrganisationResponse):
    paused_jobs_count: int = 0
