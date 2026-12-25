import uuid

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user, require_org_role
from accounts.models import User
from core.dependencies import get_db, get_storage
from core.responses import COMMON_ERROR_RESPONSES
from core.storage import FileStorage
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
    "/new",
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
    "/all",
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
    return OrganisationResponse.model_validate(
        service.update_organisation(db, org_id, payload, actor_user_id=_member.user_id)
    )


@router.post(
    "/{org_id}/logo/upload",
    response_model=OrganisationResponse,
    summary="Upload or replace an organisation logo (PNG, JPEG, or WebP)",
)
async def upload_logo(
    org_id: uuid.UUID,
    file: UploadFile = File(...),
    _member: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> OrganisationResponse:
    data = await file.read()
    org = service.upload_organisation_logo(db, org_id, storage, data=data)
    return OrganisationResponse.model_validate(org)


@router.delete(
    "/{org_id}/logo/del",
    response_model=OrganisationResponse,
    summary="Remove an organisation logo",
)
def delete_logo(
    org_id: uuid.UUID,
    _member: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> OrganisationResponse:
    org = service.delete_organisation_logo(db, org_id, storage)
    return OrganisationResponse.model_validate(org)
