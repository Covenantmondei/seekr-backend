from core.celery_app import celery_app
from core.email import EmailMessage, get_email_sender
from core.exceptions import AppException


@celery_app.task(
    bind=True,
    name="notifications.send_email",
    max_retries=3,
)
def send_email_task(
    self,
    to: str,
    subject: str,
    body: str,
    html_body: str | None = None,
) -> dict[str, str]:
    sender = get_email_sender()
    message = EmailMessage(to=to, subject=subject, body=body, html_body=html_body)
    try:
        sender.send(message)
    except AppException as exc:
        if self.request.retries < self.max_retries:
            countdown = 10 * (2**self.request.retries)
            raise self.retry(exc=exc, countdown=countdown) from exc
        return {"status": "failed", "to": to}
    return {"status": "sent", "to": to}
