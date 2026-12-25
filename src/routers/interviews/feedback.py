import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES
from interviews import service
from interviews.schemas import InterviewFeedbackCreateRequest, InterviewFeedbackResponse
from organisations.models import OrganisationMember

router = APIRouter(
    prefix="/organisations/{org_id}/interviews/{interview_id}",
    tags=["Interviews"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.post(
    "/submit-feedback",
    response_model=InterviewFeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit immutable feedback for an assigned interview (once per interviewer)",
)
def submit_feedback(
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    payload: InterviewFeedbackCreateRequest,
    actor: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> InterviewFeedbackResponse:
    return service.submit_interview_feedback(db, org_id, interview_id, actor, payload)
