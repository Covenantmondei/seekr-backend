import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from applicants.service import read_resume_bytes
from applications import service
from applications.models import ApplicationStatus
from applications.schemas import (
    ApplicationActionRequest,
    ApplicationStatusUpdateRequest,
    RecruiterApplicationDetailResponse,
    RecruiterApplicationListItem,
)
from core.dependencies import get_db, get_storage
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from core.storage import FileStorage
from organisations.models import OrganisationMember, OrganisationRole
from routers.applicants.resumes import build_resume_download_response

router = APIRouter(
    prefix="/organisations/{org_id}",
    tags=["Applications"],
    responses=COMMON_ERROR_RESPONSES,
)

REVIEW_ROLES = (
    OrganisationRole.OWNER,
    OrganisationRole.ADMIN,
    OrganisationRole.RECRUITER,
)


@router.get(
    "/applications/all",
    response_model=PaginatedResponse[RecruiterApplicationListItem],
    summary="Search and filter applications across an organisation",
)
def list_org_applications(
    org_id: uuid.UUID,
    job_id: uuid.UUID | None = None,
    statuses: list[ApplicationStatus] | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=200),
    ai_consent: bool | None = None,
    submitted_from: datetime | None = None,
    submitted_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> PaginatedResponse[RecruiterApplicationListItem]:
    return service.list_org_applications(
        db,
        org_id,
        job_id=job_id,
        statuses=statuses,
        q=q,
        ai_consent=ai_consent,
        submitted_from=submitted_from,
        submitted_to=submitted_to,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/jobs/{job_id}/applications/all",
    response_model=PaginatedResponse[RecruiterApplicationListItem],
    summary="List applications for a specific job in an organisation",
)
def list_job_applications(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    statuses: list[ApplicationStatus] | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=200),
    ai_consent: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> PaginatedResponse[RecruiterApplicationListItem]:
    return service.list_org_applications(
        db,
        org_id,
        job_id=job_id,
        statuses=statuses,
        q=q,
        ai_consent=ai_consent,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/applications/{application_id}/detail",
    response_model=RecruiterApplicationDetailResponse,
    summary="Get full application detail with applicant profile, CV metadata, and history",
)
def get_org_application(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> RecruiterApplicationDetailResponse:
    return service.get_org_application(db, org_id, application_id)


@router.get(
    "/applications/{application_id}/resume",
    summary="Download the immutable CV submitted with this application",
)
def download_application_resume(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    resume = service.get_org_application_resume(db, org_id, application_id)
    data = read_resume_bytes(storage, resume)
    return build_resume_download_response(data, resume)


@router.post(
    "/applications/{application_id}/shortlist",
    response_model=RecruiterApplicationDetailResponse,
    summary="Shortlist an application",
)
def shortlist_application(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    payload: ApplicationActionRequest | None = None,
    actor: OrganisationMember = Depends(require_org_role(*REVIEW_ROLES)),
    db: Session = Depends(get_db),
) -> RecruiterApplicationDetailResponse:
    reason = payload.reason if payload else "Shortlisted by recruiter"
    return service.update_org_application_status(
        db,
        org_id,
        application_id,
        actor.user_id,
        to_status=ApplicationStatus.SHORTLISTED,
        reason=reason,
    )


@router.post(
    "/applications/{application_id}/reject",
    response_model=RecruiterApplicationDetailResponse,
    summary="Reject an application",
)
def reject_application(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    payload: ApplicationActionRequest | None = None,
    actor: OrganisationMember = Depends(require_org_role(*REVIEW_ROLES)),
    db: Session = Depends(get_db),
) -> RecruiterApplicationDetailResponse:
    reason = payload.reason if payload else "Rejected by recruiter"
    return service.update_org_application_status(
        db,
        org_id,
        application_id,
        actor.user_id,
        to_status=ApplicationStatus.REJECTED,
        reason=reason,
    )


@router.patch(
    "/applications/{application_id}/status",
    response_model=RecruiterApplicationDetailResponse,
    summary="Transition an application stage/status with history tracking",
)
def update_application_status(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    payload: ApplicationStatusUpdateRequest,
    actor: OrganisationMember = Depends(require_org_role(*REVIEW_ROLES)),
    db: Session = Depends(get_db),
) -> RecruiterApplicationDetailResponse:
    return service.update_org_application_status(
        db,
        org_id,
        application_id,
        actor.user_id,
        to_status=payload.status,
        reason=payload.reason,
    )
