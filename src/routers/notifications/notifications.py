import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user
from accounts.models import User
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES
from notifications import service
from notifications.schemas import (
    MarkAllReadResponse,
    NotificationListResponse,
    NotificationResponse,
    UnreadCountResponse,
)

router = APIRouter(
    prefix="/notifications",
    tags=["Notifications"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.get(
    "/all",
    response_model=NotificationListResponse,
    summary="List notifications for the authenticated user",
)
def list_notifications(
    unread_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListResponse:
    return service.list_notifications(
        db,
        current_user.id,
        unread_only=unread_only,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/unread-count",
    response_model=UnreadCountResponse,
    summary="Get unread notification count",
)
def unread_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UnreadCountResponse:
    return UnreadCountResponse(unread_count=service.get_unread_count(db, current_user.id))


@router.patch(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    summary="Mark a notification as read",
)
def mark_read(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    return service.mark_as_read(db, current_user.id, notification_id)


@router.post(
    "/read-all",
    response_model=MarkAllReadResponse,
    summary="Mark all unread notifications as read",
)
def mark_all_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarkAllReadResponse:
    return MarkAllReadResponse(updated_count=service.mark_all_as_read(db, current_user.id))
