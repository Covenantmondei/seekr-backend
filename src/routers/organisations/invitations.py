import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user, require_org_role
from accounts.models import User
from core.dependencies import get_db, get_mailer
from core.email import EmailSender
from core.rate_limit import rate_limit
from core.responses import COMMON_ERROR_RESPONSES
from organisations import service
from organisations.models import InvitationStatus, OrganisationMember, OrganisationRole
from organisations.schemas import (
    InvitationAcceptRequest,
    InvitationCreateRequest,
    InvitationResponse,
    OrganisationMemberResponse,
)

# Register static /organisations/invitations/accept before /{org_id} routes.
accept_router = APIRouter(
    prefix="/organisations/invitations",
    tags=["Invitations"],
    responses=COMMON_ERROR_RESPONSES,
)

router = APIRouter(
    prefix="/organisations/{org_id}/invitations",
    tags=["Invitations"],
    responses=COMMON_ERROR_RESPONSES,
)


@accept_router.post(
    "/accept",
    response_model=OrganisationMemberResponse,
    summary="Accept an organisation invitation token",
    dependencies=[Depends(rate_limit("invite_accept", limit=10, window_seconds=60))],
)
def accept_invitation(
    payload: InvitationAcceptRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrganisationMemberResponse:
    return service.accept_invitation(db, current_user, payload.token)


@router.post(
    "/new-invite",
    response_model=InvitationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a user to join an organisation",
)
def create_invitation(
    org_id: uuid.UUID,
    payload: InvitationCreateRequest,
    actor: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
    mailer: EmailSender = Depends(get_mailer),
) -> InvitationResponse:
    invitation = service.create_invitation(db, org_id, actor, payload, mailer)
    return InvitationResponse.model_validate(invitation)


@router.get(
    "/all-invites",
    response_model=list[InvitationResponse],
    summary="List organisation invitations",
)
def list_invitations(
    org_id: uuid.UUID,
    status_filter: InvitationStatus | None = Query(default=None, alias="status"),
    _actor: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> list[InvitationResponse]:
    invitations = service.list_invitations(db, org_id, status_filter=status_filter)
    return [InvitationResponse.model_validate(inv) for inv in invitations]


@router.delete(
    "/{invitation_id}/del",
    response_model=InvitationResponse,
    summary="Revoke a pending organisation invitation",
)
def revoke_invitation(
    org_id: uuid.UUID,
    invitation_id: uuid.UUID,
    _actor: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> InvitationResponse:
    return InvitationResponse.model_validate(
        service.revoke_invitation(db, org_id, invitation_id, actor_user_id=_actor.user_id)
    )
