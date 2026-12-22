import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from organisations.models import OrganisationRole, OrganisationStatus


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _validate_password_strength(value: str) -> str:
    if not any(ch.isalpha() for ch in value) or not any(ch.isdigit() for ch in value):
        raise ValueError("Password must contain at least one letter and one number.")
    return value


NormalizedEmail = Annotated[EmailStr, Field(max_length=255)]
StrongPassword = Annotated[str, Field(min_length=8, max_length=128)]


class ApplicantRegisterRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "ada.lovelace@example.com",
                "password": "Password123!",
                "full_name": "Ada Lovelace",
                "phone": "+447700900123",
            }
        }
    )

    email: NormalizedEmail
    password: StrongPassword
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value) if isinstance(value, str) else value

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class OrganisationRegisterRequest(ApplicantRegisterRequest):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "owner@acme.example.com",
                "password": "Password123!",
                "full_name": "Grace Hopper",
                "phone": "+12025550142",
                "organisation_name": "Acme Engineering",
                "organisation_website": "https://acme.example.com",
                "organisation_industry": "Software",
                "organisation_location": "Remote",
            }
        }
    )

    organisation_name: str = Field(min_length=2, max_length=200)
    organisation_website: str | None = Field(default=None, max_length=500)
    organisation_industry: str | None = Field(default=None, max_length=120)
    organisation_location: str | None = Field(default=None, max_length=200)

    @field_validator("organisation_name")
    @classmethod
    def strip_org_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Organisation name must be at least 2 characters.")
        return cleaned


class RecruiterRegisterRequest(ApplicantRegisterRequest):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "recruiter@example.com",
                "password": "Password123!",
                "full_name": "Alan Turing",
                "phone": "+447700900456",
                "workspace_name": "Alan Turing Recruiting",
            }
        }
    )

    workspace_name: str | None = Field(default=None, min_length=2, max_length=200)


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "ada.lovelace@example.com",
                "password": "Password123!",
            }
        }
    )

    email: NormalizedEmail
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value) if isinstance(value, str) else value


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class PasswordResetRequest(BaseModel):
    email: NormalizedEmail

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value) if isinstance(value, str) else value


class PasswordResetConfirmRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "ada.lovelace@example.com",
                "otp": "482910",
                "new_password": "NewPassword456!",
            }
        }
    )

    email: NormalizedEmail
    otp: str = Field(min_length=4, max_length=10, pattern=r"^\d+$")
    new_password: StrongPassword

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value) if isinstance(value, str) else value

    @field_validator("otp", mode="before")
    @classmethod
    def strip_otp(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: StrongPassword

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _validate_password_strength(value)


class UpdateMeRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "full_name": "Ada Byron",
                "phone": "+447700900999",
            }
        }
    )

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    
    
class OrganisationMembershipSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organisation_id: uuid.UUID
    organisation_name: str
    organisation_slug: str
    organisation_status: OrganisationStatus
    is_personal: bool
    role: OrganisationRole


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    is_active: bool
    is_platform_admin: bool


class MeResponse(UserResponse):
    has_applicant_profile: bool
    applicant_profile_id: uuid.UUID | None
    organisations: list[OrganisationMembershipSummary]


class AuthResponse(BaseModel):
    user: UserResponse
    tokens: TokenPairResponse
    organisation: OrganisationMembershipSummary | None = None
