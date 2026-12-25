import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from accounts.dependencies import require_applicant
from applicants.models import ApplicantProfile
from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from interviews import service
from interviews.schemas import ApplicantInterviewResponse

router = APIRouter(
    prefix="/applicants/me/interviews",
    tags=["Interviews"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.get(
    "/all",
    response_model=PaginatedResponse[ApplicantInterviewResponse],
    summary="List the current applicant's interviews (no internal feedback)",
)
def list_my_interviews(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ApplicantInterviewResponse]:
    return service.list_applicant_interviews(db, profile.id, page=page, page_size=page_size)


@router.get(
    "/{interview_id}/detail",
    response_model=ApplicantInterviewResponse,
    summary="Get an applicant-safe interview detail",
)
def get_my_interview(
    interview_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicantInterviewResponse:
    return service.get_applicant_interview(db, profile.id, interview_id)
