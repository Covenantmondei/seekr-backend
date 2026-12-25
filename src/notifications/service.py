import logging
import math
import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from core.config import get_settings
from core.database import utcnow
from core.email import EmailMessage, EmailSender
from core.exceptions import NotFoundError
from notifications.models import Notification
from notifications.schemas import NotificationListResponse, NotificationResponse

logger = logging.getLogger("seekr.notifications")


def dispatch_email(message: EmailMessage, *, mailer: EmailSender | None = None) -> None:
    """Send an email via explicit mailer (tests) or queue it through Celery/Brevo."""
    if mailer is not None:
        try:
            mailer.send(message)
        except Exception as exc:
            logger.warning("Email send failed for to=%s: %s", message.to, type(exc).__name__)
        return

    settings = get_settings()
    if not settings.redis_url.strip() and not settings.celery_task_always_eager:
        logger.warning(
            "Skipping background email to=%s subject=%r: REDIS_URL is not configured.",
            message.to,
            message.subject,
        )
        return

    try:
        from notifications.tasks import send_email_task

        send_email_task.delay(message.to, message.subject, message.body, message.html_body)
    except Exception as exc:
        logger.warning(
            "Failed to enqueue background email to=%s: %s",
            message.to,
            type(exc).__name__,
        )


def create_notification_records(
    db: Session,
    user_ids: list[uuid.UUID],
    *,
    event_type: str,
    title: str,
    body: str,
    payload: dict[str, Any] | None = None,
) -> None:
    seen: set[uuid.UUID] = set()
    for user_id in user_ids:
        if user_id in seen:
            continue
        seen.add(user_id)
        db.add(
            Notification(
                user_id=user_id,
                event_type=event_type,
                title=title,
                body=body,
                payload=payload,
            )
        )


def get_unread_count(db: Session, user_id: uuid.UUID) -> int:
    count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
    )
    return int(count or 0)


def list_notifications(
    db: Session,
    user_id: uuid.UUID,
    *,
    unread_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> NotificationListResponse:
    base = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        base = base.where(Notification.read_at.is_(None))

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    unread_count = get_unread_count(db, user_id)
    rows = db.scalars(
        base.order_by(Notification.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return NotificationListResponse(
        items=[NotificationResponse.model_validate(row) for row in rows],
        total=total,
        unread_count=unread_count,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def mark_as_read(
    db: Session,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> NotificationResponse:
    notification = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
    )
    if notification is None:
        raise NotFoundError("Notification not found.", code="NOTIFICATION_NOT_FOUND")

    if notification.read_at is None:
        notification.read_at = utcnow()
        db.commit()
        db.refresh(notification)
    return NotificationResponse.model_validate(notification)


def mark_all_as_read(db: Session, user_id: uuid.UUID) -> int:
    result = db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=utcnow())
    )
    db.commit()
    return int(result.rowcount or 0)
