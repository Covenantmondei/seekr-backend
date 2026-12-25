import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db, get_mailer
from core.email import EmailSender
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from interviews import service
from interviews.models import InterviewStatus, InterviewType
from interviews.schemas import (
    InterviewCancelRequest,
    InterviewRescheduleRequest,
    InterviewResponse,
    InterviewScheduleRequest,
    InterviewStatusUpdateRequest,
)
from organisations.models import OrganisationMember, OrganisationRole

router = APIRouter(
    prefix="/organisations/{org_id}",
    tags=["Interviews"],
    responses=COMMON_ERROR_RESPONSES,
)

MANAGE_ROLES = (OrganisationRole.OWNER, OrganisationRole.ADMIN, OrganisationRole.RECRUITER)


@router.post(
    "/applications/{application_id}/interviews/new",
    response_model=InterviewResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule a human interview (auto-creates Google Meet link if connected)",
)
def schedule_interview(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    payload: InterviewScheduleRequest,
    actor: OrganisationMember = Depends(require_org_role(*MANAGE_ROLES)),
    db: Session = Depends(get_db),
    mailer: EmailSender = Depends(get_mailer),
) -> InterviewResponse:
    return service.schedule_interview(db, org_id, application_id, actor, payload, mailer=mailer)


@router.get(
    "/applications/{application_id}/interviews/all",
    response_model=PaginatedResponse[InterviewResponse],
    summary="List interviews for a specific application",
)
def list_application_interviews(
    org_id: uuid.UUID,
    application_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    actor: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> PaginatedResponse[InterviewResponse]:
    return service.list_org_interviews(
        db,
        org_id,
        actor,
        application_id=application_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/interviews/all",
    response_model=PaginatedResponse[InterviewResponse],
    summary="List interviews across an organisation",
)
def list_org_interviews(
    org_id: uuid.UUID,
    job_id: uuid.UUID | None = None,
    status_filter: InterviewStatus | None = Query(default=None, alias="status"),
    interview_type: InterviewType | None = None,
    assigned_to_me: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    actor: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> PaginatedResponse[InterviewResponse]:
    return service.list_org_interviews(
        db,
        org_id,
        actor,
        job_id=job_id,
        status_filter=status_filter,
        interview_type=interview_type,
        assigned_to_me=assigned_to_me,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/interviews/{interview_id}/detail",
    response_model=InterviewResponse,
    summary="Get interview details with assigned interviewers and feedback",
)
def get_interview(
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    actor: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> InterviewResponse:
    return service.get_org_interview(db, org_id, interview_id, actor)


@router.patch(
    "/interviews/{interview_id}/reschedule",
    response_model=InterviewResponse,
    summary="Reschedule an interview and update linked Google Calendar event if present",
)
def reschedule_interview(
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    payload: InterviewRescheduleRequest,
    actor: OrganisationMember = Depends(require_org_role(*MANAGE_ROLES)),
    db: Session = Depends(get_db),
    mailer: EmailSender = Depends(get_mailer),
) -> InterviewResponse:
    return service.reschedule_interview(db, org_id, interview_id, actor, payload, mailer=mailer)


@router.post(
    "/interviews/{interview_id}/cancel",
    response_model=InterviewResponse,
    summary="Cancel an interview and delete linked Google Calendar event if present",
)
def cancel_interview(
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    payload: InterviewCancelRequest | None = None,
    actor: OrganisationMember = Depends(require_org_role(*MANAGE_ROLES)),
    db: Session = Depends(get_db),
    mailer: EmailSender = Depends(get_mailer),
) -> InterviewResponse:
    req = payload or InterviewCancelRequest()
    return service.cancel_interview(db, org_id, interview_id, actor, req, mailer=mailer)


@router.patch(
    "/interviews/{interview_id}/status",
    response_model=InterviewResponse,
    summary="Mark an interview as completed or no_show",
)
def update_interview_status(
    org_id: uuid.UUID,
    interview_id: uuid.UUID,
    payload: InterviewStatusUpdateRequest,
    actor: OrganisationMember = Depends(require_org_role(*MANAGE_ROLES)),
    db: Session = Depends(get_db),
) -> InterviewResponse:
    return service.update_interview_status(db, org_id, interview_id, actor, payload.status)
