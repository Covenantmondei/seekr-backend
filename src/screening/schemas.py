import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from screening.models import EvaluationStatus


class ScreeningRecommendation(StrEnum):
    STRONG_MATCH = "strong_match"
    GOOD_MATCH = "good_match"
    PARTIAL_MATCH = "partial_match"
    WEAK_MATCH = "weak_match"


class RelevantExperienceItem(BaseModel):
    role: str = Field(max_length=200)
    company: str = Field(max_length=200)
    duration: str = Field(default="", max_length=100)
    relevance_note: str = Field(max_length=500)


class AIScreeningResult(BaseModel):
    overall_score: float = Field(ge=0.0, le=100.0)
    identified_skills: list[str] = Field(default_factory=list)
    relevant_experience: list[RelevantExperienceItem] = Field(default_factory=list)
    qualifications_assessment: str = Field(min_length=1, max_length=2000)
    missing_requirements: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    skill_gaps: list[str] = Field(default_factory=list)
    summary: str = Field(min_length=1, max_length=3000)
    recommendation: ScreeningRecommendation


class EvaluationOverrideRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "recommendation": "strong_match",
                "reason": "Portfolio demonstrates stronger FastAPI depth than CV indicates.",
            }
        }
    )

    recommendation: ScreeningRecommendation
    reason: str = Field(min_length=3, max_length=2000)


class CVEvaluationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    application_id: uuid.UUID
    status: EvaluationStatus
    overall_score: float | None
    identified_skills: list[str] | None
    relevant_experience: list[dict[str, Any]] | None
    qualifications_assessment: str | None
    missing_requirements: list[str] | None
    strengths: list[str] | None
    skill_gaps: list[str] | None
    summary: str | None
    recommendation: str | None
    model_name: str | None
    prompt_version: str | None
    criteria_snapshot: dict[str, Any] | None
    failure_reason: str | None
    attempt_count: int
    celery_task_id: str | None
    completed_at: datetime | None
    recruiter_override_recommendation: str | None
    recruiter_override_reason: str | None
    overridden_by_user_id: uuid.UUID | None
    overridden_at: datetime | None
    created_at: datetime
    updated_at: datetime
