import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from jobs import service
from jobs.models import EmploymentType
from jobs.schemas import PublicJobResponse, SkillResponse

router = APIRouter(tags=["Public Jobs"], responses=COMMON_ERROR_RESPONSES)


@router.get(
    "/jobs",
    response_model=PaginatedResponse[PublicJobResponse],
    summary="Browse and search published job vacancies",
)
def list_public_jobs(
    q: str | None = Query(default=None, max_length=200),
    location: str | None = Query(default=None, max_length=200),
    is_remote: bool | None = None,
    employment_type: EmploymentType | None = None,
    skill: list[str] | None = Query(default=None),
    organisation_id: uuid.UUID | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedResponse[PublicJobResponse]:
    return service.list_public_jobs(
        db,
        q=q,
        location=location,
        is_remote=is_remote,
        employment_type=employment_type,
        skills=skill,
        organisation_id=organisation_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=PublicJobResponse,
    summary="Get details for a published job vacancy",
)
def get_public_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> PublicJobResponse:
    return service.get_public_job(db, job_id)


@router.get(
    "/skills",
    response_model=list[SkillResponse],
    summary="Search normalized skills for autocomplete",
)
def list_skills(
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[SkillResponse]:
    return service.list_skills(db, q=q, limit=limit)
