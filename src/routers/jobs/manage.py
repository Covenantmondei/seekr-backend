import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse
from jobs import service
from jobs.models import EmploymentType, JobStatus
from jobs.schemas import (
    JobCreateRequest,
    JobResponse,
    JobScreeningUpdateRequest,
    JobUpdateRequest,
)
from organisations.models import OrganisationMember, OrganisationRole

router = APIRouter(
    prefix="/organisations/{org_id}/jobs",
    tags=["Jobs"],
    responses=COMMON_ERROR_RESPONSES,
)

JOB_WRITE_ROLES = (
    OrganisationRole.OWNER,
    OrganisationRole.ADMIN,
    OrganisationRole.RECRUITER,
)


@router.post(
    "/new",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft job vacancy",
)
def create_job(
    org_id: uuid.UUID,
    payload: JobCreateRequest,
    actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.create_job(db, org_id, actor.user_id, payload)


@router.get(
    "/all",
    response_model=PaginatedResponse[JobResponse],
    summary="List job vacancies for an organisation",
)
def list_org_jobs(
    org_id: uuid.UUID,
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    employment_type: EmploymentType | None = None,
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> PaginatedResponse[JobResponse]:
    return service.list_org_jobs(
        db,
        org_id,
        status_filter=status_filter,
        employment_type=employment_type,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{job_id}/detail",
    response_model=JobResponse,
    summary="Get an organisation job vacancy",
)
def get_org_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.get_org_job(db, org_id, job_id)


@router.patch(
    "/{job_id}/update",
    response_model=JobResponse,
    summary="Edit a job vacancy",
)
def update_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    payload: JobUpdateRequest,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.update_job(db, org_id, job_id, payload)


@router.delete(
    "/{job_id}",
    response_model=MessageResponse,
    summary="Soft-delete a job vacancy",
)
def delete_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.delete_job(db, org_id, job_id, actor_user_id=_actor.user_id)
    return MessageResponse(message="Job deleted successfully.")


@router.post(
    "/{job_id}/publish",
    response_model=JobResponse,
    summary="Publish a job vacancy (verified organisations only)",
)
def publish_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.publish_job(db, org_id, job_id, actor_user_id=_actor.user_id)


@router.post(
    "/{job_id}/pause",
    response_model=JobResponse,
    summary="Pause a published job vacancy",
)
def pause_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.pause_job(db, org_id, job_id, actor_user_id=_actor.user_id)


@router.post(
    "/{job_id}/close",
    response_model=JobResponse,
    summary="Close a job vacancy",
)
def close_job(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.close_job(db, org_id, job_id, actor_user_id=_actor.user_id)


@router.put(
    "/{job_id}/screening",
    response_model=JobResponse,
    summary="Configure AI CV screening toggle and criteria for a job",
)
def update_screening(
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    payload: JobScreeningUpdateRequest,
    _actor: OrganisationMember = Depends(require_org_role(*JOB_WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> JobResponse:
    return service.update_screening_config(
        db, org_id, job_id, payload, actor_user_id=_actor.user_id
    )
