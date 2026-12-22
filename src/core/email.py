import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("seekr.email")


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str
    html_body: str | None = None


class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailSender:
    """Development email sender that logs messages instead of sending SMTP."""

    def send(self, message: EmailMessage) -> None:
        logger.info(
            "EMAIL SENT | to=%s | subject=%s\n%s",
            message.to,
            message.subject,
            message.body,
        )


def get_email_sender() -> EmailSender:
    return ConsoleEmailSender()


def build_password_reset_email(
    *,
    to: str,
    full_name: str,
    otp: str,
    expires_minutes: int,
) -> EmailMessage:
    body = (
        f"Hi {full_name},\n\n"
        f"Your Seekr password reset code is: {otp}\n\n"
        f"This code expires in {expires_minutes} minutes.\n\n"
        "If you did not request a password reset, you can safely ignore this email.\n"
    )
    return EmailMessage(to=to, subject="Your Seekr password reset code", body=body)


def build_organisation_invitation_email(
    *,
    to: str,
    organisation_name: str,
    role: str,
    token: str,
    expires_days: int,
    frontend_url: str,
) -> EmailMessage:
    link = f"{frontend_url.rstrip('/')}/invitations/accept?token={token}"
    body = (
        "Hello,\n\n"
        f"You have been invited to join {organisation_name} on Seekr as a {role}.\n\n"
        "Accept your invitation using the link below:\n"
        f"{link}\n\n"
        f"Invitation token: {token}\n\n"
        f"This invitation expires in {expires_days} days.\n"
        "If you were not expecting this invitation, you can safely ignore this email.\n"
    )
    return EmailMessage(
        to=to,
        subject=f"Invitation to join {organisation_name} on Seekr",
        body=body,
    )
