import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobs.models import EmploymentType, JobStatus


class ScreeningCriteriaSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_years_experience: int | None = Field(default=None, ge=0, le=50)
    required_education: str | None = Field(default=None, max_length=200)
    focus_areas: list[str] = Field(default_factory=list)
    custom_instructions: str | None = Field(default=None, max_length=2000)


class JobScreeningUpdateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "ai_screening_enabled": True,
                "screening_criteria": {
                    "min_years_experience": 3,
                    "required_education": "Bachelor's in Computer Science or equivalent",
                    "focus_areas": ["API design", "PostgreSQL", "testing"],
                    "custom_instructions": "Prioritize production FastAPI experience.",
                },
            }
        }
    )

    ai_screening_enabled: bool
    screening_criteria: ScreeningCriteriaSchema | None = None


class SkillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    display_name: str


class JobCreateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Senior Python Backend Engineer",
                "description": "Design and maintain scalable FastAPI microservices.",
                "responsibilities": "Build APIs, mentor engineers, own database design.",
                "qualifications": "BSc in Computer Science or equivalent experience.",
                "experience_level": "Senior",
                "employment_type": "full_time",
                "salary_min": "80000.00",
                "salary_max": "110000.00",
                "salary_currency": "USD",
                "location": "London, UK",
                "is_remote": True,
                "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                "preferred_skills": ["Docker", "Redis"],
                "ai_screening_enabled": True,
                "screening_criteria": {
                    "min_years_experience": 4,
                    "focus_areas": ["Python", "SQLAlchemy"],
                },
            }
        }
    )

    title: str = Field(min_length=2, max_length=200)
    description: str = Field(min_length=10)
    responsibilities: str | None = None
    qualifications: str | None = None
    experience_level: str | None = Field(default=None, max_length=100)
    employment_type: EmploymentType
    salary_min: Decimal | None = Field(default=None, ge=0)
    salary_max: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, min_length=3, max_length=3)
    location: str | None = Field(default=None, max_length=200)
    is_remote: bool = False
    application_deadline: datetime | None = None
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    ai_screening_enabled: bool = True
    screening_criteria: ScreeningCriteriaSchema | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Job title must be at least 2 characters.")
        return cleaned

    @field_validator("salary_currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None

    @model_validator(mode="after")
    def validate_salary_range(self) -> "JobCreateRequest":
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_min > self.salary_max
        ):
            raise ValueError("salary_min cannot be greater than salary_max.")
        return self


class JobUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, min_length=10)
    responsibilities: str | None = None
    qualifications: str | None = None
    experience_level: str | None = Field(default=None, max_length=100)
    employment_type: EmploymentType | None = None
    salary_min: Decimal | None = Field(default=None, ge=0)
    salary_max: Decimal | None = Field(default=None, ge=0)
    salary_currency: str | None = Field(default=None, min_length=3, max_length=3)
    location: str | None = Field(default=None, max_length=200)
    is_remote: bool | None = None
    application_deadline: datetime | None = None
    required_skills: list[str] | None = None
    preferred_skills: list[str] | None = None
    ai_screening_enabled: bool | None = None
    screening_criteria: ScreeningCriteriaSchema | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Job title must be at least 2 characters.")
        return cleaned

    @field_validator("salary_currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None


class JobOrganisationSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    location: str | None
    logo_url: str | None


class PublicJobResponse(BaseModel):
    id: uuid.UUID
    organisation: JobOrganisationSummary
    title: str
    description: str
    responsibilities: str | None
    qualifications: str | None
    experience_level: str | None
    employment_type: EmploymentType
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    location: str | None
    is_remote: bool
    application_deadline: datetime | None
    status: JobStatus
    published_at: datetime | None
    required_skills: list[SkillResponse]
    preferred_skills: list[SkillResponse]
    created_at: datetime
    updated_at: datetime


class JobResponse(PublicJobResponse):
    organisation_id: uuid.UUID
    created_by_user_id: uuid.UUID | None
    closed_at: datetime | None
    ai_screening_enabled: bool
    screening_criteria: dict | None
