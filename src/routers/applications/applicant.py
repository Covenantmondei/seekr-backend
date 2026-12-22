import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_applicant
from applicants.models import ApplicantProfile
from applications import service
from applications.models import ApplicationStatus
from applications.schemas import (
    ApplicationActionRequest,
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationSummaryResponse,
)
from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES

apply_router = APIRouter(tags=["Applications"], responses=COMMON_ERROR_RESPONSES)
router = APIRouter(
    prefix="/applicants/me/applications",
    tags=["Applications"],
    responses=COMMON_ERROR_RESPONSES,
)


@apply_router.post(
    "/jobs/{job_id}/applications/apply",
    response_model=ApplicationDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Apply for a published job with a chosen CV and AI consent",
)
def apply_for_job(
    job_id: uuid.UUID,
    payload: ApplicationCreateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return service.submit_application(db, profile, job_id, payload)


@router.get(
    "/all",
    response_model=PaginatedResponse[ApplicationSummaryResponse],
    summary="List the current applicant's applications",
)
def list_my_applications(
    status_filter: ApplicationStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ApplicationSummaryResponse]:
    return service.list_applicant_applications(
        db,
        profile.id,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{application_id}/detail",
    response_model=ApplicationDetailResponse,
    summary="Get application detail and stage history",
)
def get_my_application(
    application_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return service.get_applicant_application(db, profile.id, application_id)


@router.post(
    "/{application_id}/withdraw",
    response_model=ApplicationDetailResponse,
    summary="Withdraw an application before a final decision",
)
def withdraw_my_application(
    application_id: uuid.UUID,
    payload: ApplicationActionRequest | None = None,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    reason = payload.reason if payload else None
    return service.withdraw_application(db, profile, application_id, reason=reason)
