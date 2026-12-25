import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from accounts.dependencies import require_org_role, require_platform_admin
from accounts.models import User
from audit import service
from audit.schemas import AuditLogResponse
from core.dependencies import get_db
from core.pagination import PaginatedResponse
from core.responses import COMMON_ERROR_RESPONSES
from organisations.models import OrganisationMember, OrganisationRole

admin_router = APIRouter(
    prefix="/admin/audit-logs",
    tags=["Audit Logs"],
    responses=COMMON_ERROR_RESPONSES,
)

org_router = APIRouter(
    prefix="/organisations/{org_id}/audit-logs",
    tags=["Audit Logs"],
    responses=COMMON_ERROR_RESPONSES,
)


@admin_router.get(
    "/all",
    response_model=PaginatedResponse[AuditLogResponse],
    summary="List platform-wide audit logs (platform admin only)",
)
def list_admin_audit_logs(
    organisation_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=120),
    resource_type: str | None = Query(default=None, max_length=100),
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AuditLogResponse]:
    return service.list_audit_logs(
        db,
        organisation_id=organisation_id,
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        created_from=created_from,
        created_to=created_to,
        page=page,
        page_size=page_size,
    )


@org_router.get(
    "/all",
    response_model=PaginatedResponse[AuditLogResponse],
    summary="List audit logs scoped to an organisation (owner/admin only)",
)
def list_organisation_audit_logs(
    org_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=120),
    resource_type: str | None = Query(default=None, max_length=100),
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _actor: OrganisationMember = Depends(
        require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
    ),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AuditLogResponse]:
    return service.list_audit_logs(
        db,
        organisation_id=org_id,
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        created_from=created_from,
        created_to=created_to,
        page=page,
        page_size=page_size,
    )
