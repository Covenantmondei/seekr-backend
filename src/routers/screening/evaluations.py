import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES
from organisations.models import OrganisationMember, OrganisationRole
from screening import service
from screening.schemas import CVEvaluationResponse, EvaluationOverrideRequest

router = APIRouter(
    prefix="/organisations/{org_id}/applications/{application_id}/evaluations",
    tags=["AI Screening"],
    responses=COMMON_ERROR_RESPONSES,
)

REVIEW_ROLES = (
    OrganisationRole.OWNER,
    OrganisationRole.ADMIN,
    OrganisationRole.RECRUITER,
)


@router.get(
    "/all",
    response_model=list[CVEvaluationResponse],
    summary="List all AI CV screening evaluations for an application",
)
def list_evaluations(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> list[CVEvaluationResponse]:
    return service.list_application_evaluations(db, org_id, application_id)


@router.get(
    "/{evaluation_id}/detail",
    response_model=CVEvaluationResponse,
    summary="Get an AI CV evaluation report and status",
)
def get_evaluation(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    evaluation_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> CVEvaluationResponse:
    return service.get_application_evaluation(db, org_id, application_id, evaluation_id)


@router.post(
    "/retry",
    response_model=CVEvaluationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Create a new evaluation row and re-queue AI CV screening",
)
def retry_evaluation(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    actor: OrganisationMember = Depends(require_org_role(*REVIEW_ROLES)),
    db: Session = Depends(get_db),
) -> CVEvaluationResponse:
    return service.retry_application_evaluation(db, org_id, application_id, actor.user_id)


@router.patch(
    "/{evaluation_id}/override",
    response_model=CVEvaluationResponse,
    summary="Record a recruiter override on an AI evaluation without altering AI output",
)
def override_evaluation(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    evaluation_id: uuid.UUID,
    payload: EvaluationOverrideRequest,
    actor: OrganisationMember = Depends(require_org_role(*REVIEW_ROLES)),
    db: Session = Depends(get_db),
) -> CVEvaluationResponse:
    return service.override_evaluation(
        db,
        org_id,
        application_id,
        evaluation_id,
        actor.user_id,
        payload,
    )
