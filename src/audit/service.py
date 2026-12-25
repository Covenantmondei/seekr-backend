import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from audit.models import AuditLog
from audit.schemas import AuditLogResponse
from core.pagination import PaginatedResponse

_SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "secret",
    "token",
    "otp",
    "api_key",
    "authorization",
    "cv_text",
    "extracted_text",
)


def _sanitize_details(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if any(fragment in key_lower for fragment in _SENSITIVE_KEY_FRAGMENTS):
                continue
            cleaned[k] = _sanitize_details(v)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_details(item) for item in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def record_audit_log(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Append an audit log entry inside the caller's database transaction."""
    entry = AuditLog(
        user_id=user_id,
        organisation_id=organisation_id,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=_sanitize_details(details) if details is not None else None,
        ip_address=ip_address,
    )
    db.add(entry)
    return entry


def list_audit_logs(
    db: Session,
    *,
    organisation_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedResponse[AuditLogResponse]:
    stmt = select(AuditLog)
    count_stmt = select(func.count(AuditLog.id))

    filters = []
    if organisation_id is not None:
        filters.append(AuditLog.organisation_id == organisation_id)
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if action is not None and action.strip():
        filters.append(AuditLog.action == action.strip())
    if resource_type is not None and resource_type.strip():
        filters.append(AuditLog.resource_type == resource_type.strip())
    if created_from is not None:
        filters.append(AuditLog.created_at >= created_from)
    if created_to is not None:
        filters.append(AuditLog.created_at <= created_to)

    if filters:
        stmt = stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedResponse.build(
        items=[AuditLogResponse.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )
