import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from interviews.models import (
    GoogleSyncStatus,
    InterviewRecommendation,
    InterviewStatus,
    InterviewType,
)


class InterviewScheduleRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "interview_type": "video",
                "scheduled_at": "2027-01-15T14:00:00Z",
                "duration_minutes": 45,
                "location_or_link": "https://meet.google.com/manual-fallback",
                "instructions": "Prepare a walkthrough of a backend project you shipped.",
                "interviewer_member_ids": [],
                "auto_create_meet": True,
            }
        }
    )

    interview_type: InterviewType
    scheduled_at: datetime
    duration_minutes: int = Field(default=60, ge=15, le=480)
    location_or_link: str | None = Field(default=None, max_length=500)
    instructions: str | None = Field(default=None, max_length=5000)
    interviewer_member_ids: list[uuid.UUID] = Field(default_factory=list)
    auto_create_meet: bool = True


class InterviewRescheduleRequest(BaseModel):
    scheduled_at: datetime
    duration_minutes: int | None = Field(default=None, ge=15, le=480)
    location_or_link: str | None = Field(default=None, max_length=500)
    instructions: str | None = Field(default=None, max_length=5000)
    interviewer_member_ids: list[uuid.UUID] | None = None


class InterviewCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class InterviewStatusUpdateRequest(BaseModel):
    status: Literal[InterviewStatus.COMPLETED, InterviewStatus.NO_SHOW]


class InterviewFeedbackCreateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "rating": 4,
                "recommendation": "yes",
                "strengths": "Clear system design and solid FastAPI fundamentals.",
                "concerns": "Limited distributed caching experience.",
                "comments": "Recommended for the next stage.",
            }
        }
    )

    rating: int | None = Field(default=None, ge=1, le=5)
    recommendation: InterviewRecommendation
    strengths: str | None = Field(default=None, max_length=3000)
    concerns: str | None = Field(default=None, max_length=3000)
    comments: str | None = Field(default=None, max_length=3000)


class InterviewFeedbackResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    interview_interviewer_id: uuid.UUID
    rating: int | None
    recommendation: InterviewRecommendation
    strengths: str | None
    concerns: str | None
    comments: str | None
    submitted_at: datetime
    created_at: datetime
    updated_at: datetime


class InterviewInterviewerResponse(BaseModel):
    assignment_id: uuid.UUID
    member_id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    email: str
    feedback: InterviewFeedbackResponse | None = None


class InterviewResponse(BaseModel):
    id: uuid.UUID
    application_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    applicant_name: str
    applicant_email: str
    interview_type: InterviewType
    status: InterviewStatus
    scheduled_at: datetime
    duration_minutes: int
    location_or_link: str | None
    instructions: str | None
    cancellation_reason: str | None
    google_event_id: str | None
    google_meet_link: str | None
    google_sync_status: GoogleSyncStatus | None
    google_sync_error: str | None
    interviewers: list[InterviewInterviewerResponse]
    created_at: datetime
    updated_at: datetime


class ApplicantInterviewResponse(BaseModel):
    """Applicant-safe interview view (no internal feedback, ratings, or sync errors)."""

    id: uuid.UUID
    application_id: uuid.UUID
    job_id: uuid.UUID
    job_title: str
    organisation_name: str
    interview_type: InterviewType
    status: InterviewStatus
    scheduled_at: datetime
    duration_minutes: int
    location_or_link: str | None
    instructions: str | None
    cancellation_reason: str | None
    created_at: datetime
    updated_at: datetime
