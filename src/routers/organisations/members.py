import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse
from organisations import service
from organisations.models import OrganisationMember, OrganisationRole
from organisations.schemas import MemberRoleUpdateRequest, OrganisationMemberResponse

router = APIRouter(
    prefix="/organisations/{org_id}/members",
    tags=["Members"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.get(
    "/all",
    response_model=list[OrganisationMemberResponse],
    summary="List active members of an organisation",
)
def list_members(
    org_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> list[OrganisationMemberResponse]:
    return service.list_members(db, org_id)


@router.patch(
    "/{member_id}/update",
    response_model=OrganisationMemberResponse,
    summary="Change a member's organisation role",
)
def update_member_role(
    org_id: uuid.UUID,
    member_id: uuid.UUID,
    payload: MemberRoleUpdateRequest,
    actor: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> OrganisationMemberResponse:
    return service.update_member_role(db, org_id, member_id, actor, payload.role)


@router.delete(
    "/{member_id}/remove",
    response_model=MessageResponse,
    summary="Remove a member from an organisation (or leave)",
)
def remove_member(
    org_id: uuid.UUID,
    member_id: uuid.UUID,
    actor: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.remove_member(db, org_id, member_id, actor)
    return MessageResponse(message="Member removed from organisation.")
