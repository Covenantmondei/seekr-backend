import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user, require_org_role
from accounts.models import User
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES
from organisations import service
from organisations.models import OrganisationMember, OrganisationRole
from organisations.schemas import (
    OrganisationCreateRequest,
    OrganisationResponse,
    OrganisationUpdateRequest,
    OrganisationWithRoleResponse,
)

router = APIRouter(
    prefix="/organisations", tags=["Organisations"], responses=COMMON_ERROR_RESPONSES
)


@router.post(
    "",
    response_model=OrganisationWithRoleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new organisation workspace",
)
def create_organisation(
    payload: OrganisationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrganisationWithRoleResponse:
    return service.create_organisation(db, current_user, payload)


@router.get(
    "",
    response_model=list[OrganisationWithRoleResponse],
    summary="List organisations the current user belongs to",
)
def list_my_organisations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrganisationWithRoleResponse]:
    return service.list_user_organisations(db, current_user.id)


@router.get(
    "/{org_id}/details",
    response_model=OrganisationResponse,
    summary="Get organisation profile",
)
def get_organisation(
    org_id: uuid.UUID,
    _member: OrganisationMember = Depends(require_org_role()),
    db: Session = Depends(get_db),
) -> OrganisationResponse:
    return OrganisationResponse.model_validate(service.get_organisation(db, org_id))


@router.patch(
    "/{org_id}/update",
    response_model=OrganisationResponse,
    summary="Update organisation profile",
)
def update_organisation(
    org_id: uuid.UUID,
    payload: OrganisationUpdateRequest,
    _member: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> OrganisationResponse:
    return OrganisationResponse.model_validate(service.update_organisation(db, org_id, payload))
