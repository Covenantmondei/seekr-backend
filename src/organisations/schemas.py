import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from organisations.models import InvitationStatus, OrganisationRole, OrganisationStatus


def _normalize_email(value: str) -> str:
    return value.strip().lower()


NormalizedEmail = Annotated[EmailStr, Field(max_length=255)]


class OrganisationCreateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Northstar Labs",
                "description": "Cloud infrastructure and developer tooling.",
                "website": "https://northstar.example.com",
                "industry": "Software",
                "location": "London, UK",
            }
        }
    )

    name: str = Field(min_length=2, max_length=200)
    description: str | None = None
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=200)
    logo_url: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Organisation name must be at least 2 characters.")
        return cleaned


class OrganisationUpdateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "description": "Updated company description.",
                "location": "Remote",
            }
        }
    )

    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=200)
    logo_url: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Organisation name must be at least 2 characters.")
        return cleaned


class OrganisationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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
    created_at: datetime
    updated_at: datetime


class OrganisationWithRoleResponse(OrganisationResponse):
    role: OrganisationRole


class OrganisationMemberResponse(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    role: OrganisationRole
    is_active: bool
    created_at: datetime
    updated_at: datetime


class MemberRoleUpdateRequest(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"role": "recruiter"}})

    role: OrganisationRole


class InvitationCreateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "hiring.manager@acme.example.com",
                "role": "recruiter",
            }
        }
    )

    email: NormalizedEmail
    role: OrganisationRole

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value) if isinstance(value, str) else value


class InvitationAcceptRequest(BaseModel):
    token: str = Field(min_length=1)


class InvitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organisation_id: uuid.UUID
    email: str
    role: OrganisationRole
    status: InvitationStatus
    expires_at: datetime
    accepted_at: datetime | None
    invited_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
