import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobs.schemas import SkillResponse


class ApplicantProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "headline": "Senior Python Backend Engineer",
                "summary": "6+ years building FastAPI and PostgreSQL services.",
                "location": "London, UK",
                "linkedin_url": "https://linkedin.com/in/ada-lovelace",
                "portfolio_url": "https://ada.example.com",
                "years_of_experience": 6,
            }
        }
    )

    headline: str | None = Field(default=None, max_length=200)
    summary: str | None = None
    location: str | None = Field(default=None, max_length=200)
    linkedin_url: str | None = Field(default=None, max_length=500)
    portfolio_url: str | None = Field(default=None, max_length=500)
    years_of_experience: int | None = Field(default=None, ge=0, le=70)


class EducationCreateRequest(BaseModel):
    institution: str = Field(min_length=1, max_length=200)
    degree: str = Field(min_length=1, max_length=150)
    field_of_study: str | None = Field(default=None, max_length=150)
    start_date: date | None = None
    end_date: date | None = None
    grade: str | None = Field(default=None, max_length=50)
    description: str | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "EducationCreateRequest":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date cannot be earlier than start_date.")
        return self


class EducationUpdateRequest(BaseModel):
    institution: str | None = Field(default=None, min_length=1, max_length=200)
    degree: str | None = Field(default=None, min_length=1, max_length=150)
    field_of_study: str | None = Field(default=None, max_length=150)
    start_date: date | None = None
    end_date: date | None = None
    grade: str | None = Field(default=None, max_length=50)
    description: str | None = None


class EducationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    institution: str
    degree: str
    field_of_study: str | None
    start_date: date | None
    end_date: date | None
    grade: str | None
    description: str | None
    created_at: datetime
    updated_at: datetime


class WorkExperienceCreateRequest(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=150)
    location: str | None = Field(default=None, max_length=200)
    start_date: date
    end_date: date | None = None
    is_current: bool = False
    description: str | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "WorkExperienceCreateRequest":
        if self.is_current:
            self.end_date = None
        elif self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date cannot be earlier than start_date.")
        return self


class WorkExperienceUpdateRequest(BaseModel):
    company: str | None = Field(default=None, min_length=1, max_length=200)
    title: str | None = Field(default=None, min_length=1, max_length=150)
    location: str | None = Field(default=None, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    is_current: bool | None = None
    description: str | None = None


class WorkExperienceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company: str
    title: str
    location: str | None
    start_date: date
    end_date: date | None
    is_current: bool
    description: str | None
    created_at: datetime
    updated_at: datetime


class CertificationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    issuing_organization: str = Field(min_length=1, max_length=200)
    issue_date: date | None = None
    expiry_date: date | None = None
    credential_id: str | None = Field(default=None, max_length=150)
    credential_url: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_dates(self) -> "CertificationCreateRequest":
        if self.issue_date and self.expiry_date and self.expiry_date < self.issue_date:
            raise ValueError("expiry_date cannot be earlier than issue_date.")
        return self


class CertificationUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    issuing_organization: str | None = Field(default=None, min_length=1, max_length=200)
    issue_date: date | None = None
    expiry_date: date | None = None
    credential_id: str | None = Field(default=None, max_length=150)
    credential_url: str | None = Field(default=None, max_length=500)


class CertificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    issuing_organization: str
    issue_date: date | None
    expiry_date: date | None
    credential_id: str | None
    credential_url: str | None
    created_at: datetime
    updated_at: datetime


class ApplicantSkillInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    proficiency: str | None = Field(default=None, max_length=50)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        if not cleaned:
            raise ValueError("Skill name cannot be blank.")
        return cleaned


class ApplicantSkillsReplaceRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "skills": [
                    {"name": "Python", "proficiency": "expert"},
                    {"name": "FastAPI", "proficiency": "advanced"},
                ]
            }
        }
    )

    skills: list[ApplicantSkillInput] = Field(default_factory=list)


class ApplicantSkillResponse(BaseModel):
    skill: SkillResponse
    proficiency: str | None


class ResumeResponse(BaseModel):
    id: uuid.UUID
    title: str
    original_filename: str
    content_type: str
    file_size_bytes: int
    checksum_sha256: str
    version: int
    is_deleted: bool
    created_at: datetime
    updated_at: datetime


class ApplicantProfileBaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    headline: str | None
    summary: str | None
    location: str | None
    linkedin_url: str | None
    portfolio_url: str | None
    years_of_experience: int | None
    created_at: datetime
    updated_at: datetime


class ApplicantProfileResponse(ApplicantProfileBaseResponse):
    education: list[EducationResponse]
    work_experiences: list[WorkExperienceResponse]
    certifications: list[CertificationResponse]
    skills: list[ApplicantSkillResponse]
    resumes: list[ResumeResponse]
