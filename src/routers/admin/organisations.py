import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from accounts.dependencies import require_platform_admin
from accounts.models import User
from admin import service
from admin.schemas import (
    AdminOrganisationActionResponse,
    AdminOrganisationResponse,
    SuspendOrganisationRequest,
)
from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from organisations.models import OrganisationStatus

router = APIRouter(
    prefix="/admin/organisations",
    tags=["Platform Admin"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.get(
    "/all",
    response_model=PaginatedResponse[AdminOrganisationResponse],
    summary="List all organisations (platform admin only)",
)
def list_organisations(
    status_filter: OrganisationStatus | None = Query(default=None, alias="status"),
    is_personal: bool | None = None,
    q: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AdminOrganisationResponse]:
    return service.list_organisations(
        db,
        status_filter=status_filter,
        is_personal=is_personal,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{org_id}/detail",
    response_model=AdminOrganisationResponse,
    summary="Get organisation details and counts (platform admin only)",
)
def get_organisation(
    org_id: uuid.UUID,
    _admin: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> AdminOrganisationResponse:
    return service.get_organisation_detail(db, org_id)


@router.post(
    "/{org_id}/verify",
    response_model=AdminOrganisationActionResponse,
    summary="Verify an organisation so it can publish job vacancies (platform admin only)",
)
def verify_organisation(
    org_id: uuid.UUID,
    _admin: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> AdminOrganisationActionResponse:
    return service.verify_organisation(db, org_id, actor_user_id=_admin.id)


@router.post(
    "/{org_id}/suspend",
    response_model=AdminOrganisationActionResponse,
    summary="Suspend an organisation and pause all its published jobs (platform admin only)",
)
def suspend_organisation(
    org_id: uuid.UUID,
    payload: SuspendOrganisationRequest,
    _admin: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> AdminOrganisationActionResponse:
    return service.suspend_organisation(db, org_id, payload.reason, actor_user_id=_admin.id)
