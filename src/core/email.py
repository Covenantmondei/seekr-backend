import html
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from core.config import get_settings
from core.exceptions import AppException

logger = logging.getLogger("seekr.email")

BREVO_SEND_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str
    html_body: str | None = None


class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> None: ...


class BrevoEmailSender:
    """Transactional email sender backed by Brevo's REST API."""

    def __init__(
        self,
        *,
        api_key: str,
        sender_email: str,
        sender_name: str = "Seekr",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.sender_email = sender_email
        self.sender_name = sender_name
        self.timeout_seconds = timeout_seconds

    def send(self, message: EmailMessage) -> None:
        payload: dict[str, object] = {
            "sender": {"email": self.sender_email, "name": self.sender_name},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "textContent": message.body,
        }
        if message.html_body is not None:
            payload["htmlContent"] = message.html_body

        headers = {
            "api-key": self.api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }

        try:
            response = httpx.post(
                BREVO_SEND_EMAIL_URL,
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            logger.error("Brevo email request failed for to=%s: %s", message.to, type(exc).__name__)
            raise AppException(
                "Failed to send email.",
                code="EMAIL_DELIVERY_ERROR",
                status_code=502,
            ) from exc

        if response.status_code >= 400:
            logger.error(
                "Brevo email rejected | status=%s | to=%s | subject=%s",
                response.status_code,
                message.to,
                message.subject,
            )
            raise AppException(
                "Failed to send email.",
                code="EMAIL_DELIVERY_ERROR",
                status_code=502,
            )

        message_id = None
        try:
            message_id = response.json().get("messageId")
        except ValueError:
            message_id = None
        logger.info(
            "Brevo email sent | to=%s | subject=%s | message_id=%s",
            message.to,
            message.subject,
            message_id,
        )


def get_email_sender() -> EmailSender:
    settings = get_settings()
    return BrevoEmailSender(
        api_key=settings.brevo_api_key,
        sender_email=settings.brevo_sender_email,
        sender_name=settings.brevo_sender_name,
        timeout_seconds=settings.brevo_timeout_seconds,
    )


def build_password_reset_email(
    *,
    to: str,
    full_name: str,
    otp: str,
    expires_minutes: int,
) -> EmailMessage:
    safe_name = html.escape(full_name)
    safe_otp = html.escape(otp)
    body = (
        f"Hi {full_name},\n\n"
        f"Your Seekr password reset code is: {otp}\n\n"
        f"This code expires in {expires_minutes} minutes.\n\n"
        "If you did not request a password reset, you can safely ignore this email.\n"
    )
    html_body = (
        "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
        "max-width: 520px; margin: 0 auto; color: #111827;'>"
        f"<p>Hi {safe_name},</p>"
        "<p>Use the verification code below to reset your Seekr password:</p>"
        f"<p style='font-size: 28px; font-weight: 700; letter-spacing: 6px; "
        f"background: #f3f4f6; padding: 14px 20px; border-radius: 8px; "
        f"display: inline-block; margin: 8px 0;'>{safe_otp}</p>"
        f"<p>This code expires in {expires_minutes} minutes.</p>"
        "<p style='color: #6b7280; font-size: 13px;'>"
        "If you did not request a password reset, you can safely ignore this email.</p>"
        "</div>"
    )
    return EmailMessage(
        to=to,
        subject="Your Seekr password reset code",
        body=body,
        html_body=html_body,
    )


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
    safe_org = html.escape(organisation_name)
    safe_role = html.escape(role)
    safe_link = html.escape(link, quote=True)
    safe_token = html.escape(token)
    body = (
        "Hello,\n\n"
        f"You have been invited to join {organisation_name} on Seekr as a {role}.\n\n"
        "Accept your invitation using the link below:\n"
        f"{link}\n\n"
        f"Invitation token: {token}\n\n"
        f"This invitation expires in {expires_days} days.\n"
        "If you were not expecting this invitation, you can safely ignore this email.\n"
    )
    html_body = (
        "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
        "max-width: 520px; margin: 0 auto; color: #111827;'>"
        "<p>Hello,</p>"
        f"<p>You have been invited to join <strong>{safe_org}</strong> on Seekr "
        f"as a <strong>{safe_role}</strong>.</p>"
        f"<p style='margin: 20px 0;'>"
        f"<a href='{safe_link}' style='background: #111827; color: #ffffff; "
        f"padding: 12px 20px; text-decoration: none; border-radius: 6px; "
        f"display: inline-block;'>Accept Invitation</a></p>"
        f"<p style='font-size: 13px; color: #374151;'>"
        f"Or use this token: <code>{safe_token}</code></p>"
        f"<p style='font-size: 13px; color: #6b7280;'>"
        f"This invitation expires in {expires_days} days. "
        "If you were not expecting this invitation, you can safely ignore this email.</p>"
        "</div>"
    )
    return EmailMessage(
        to=to,
        subject=f"Invitation to join {organisation_name} on Seekr",
        body=body,
        html_body=html_body,
    )


def build_screening_result_email(
    *,
    to: str,
    recipient_name: str,
    job_title: str,
    applicant_name: str,
    status: str,
    score: float | None = None,
    recommendation: str | None = None,
    failure_reason: str | None = None,
) -> EmailMessage:
    safe_recipient = html.escape(recipient_name)
    safe_job = html.escape(job_title)
    safe_applicant = html.escape(applicant_name)

    if status == "completed":
        subject = f"AI screening completed: {applicant_name} — {job_title}"
        score_text = f"{score:.1f}/100" if score is not None else "N/A"
        rec_text = recommendation.replace("_", " ").title() if recommendation else "N/A"
        body = (
            f"Hi {recipient_name},\n\n"
            f"AI CV screening has completed for {applicant_name} ({job_title}).\n"
            f"Match score: {score_text}\n"
            f"Recommendation: {rec_text}\n\n"
            "Please review the evaluation report in Seekr before making a hiring decision.\n"
        )
        html_body = (
            "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
            "max-width: 520px; margin: 0 auto; color: #111827;'>"
            f"<p>Hi {safe_recipient},</p>"
            f"<p>AI CV screening completed for <strong>{safe_applicant}</strong> "
            f"for <strong>{safe_job}</strong>.</p>"
            f"<p><strong>Match score:</strong> {html.escape(score_text)}<br/>"
            f"<strong>Recommendation:</strong> {html.escape(rec_text)}</p>"
            "<p style='color: #6b7280; font-size: 13px;'>"
            "AI evaluations are assistive only. Please review the full report in Seekr.</p>"
            "</div>"
        )
    else:
        subject = f"AI screening failed: {applicant_name} — {job_title}"
        reason_text = failure_reason or "An unexpected error occurred."
        body = (
            f"Hi {recipient_name},\n\n"
            f"AI CV screening failed for {applicant_name} ({job_title}).\n"
            f"Reason: {reason_text}\n\n"
            "The application is available for manual review or you can retry screening in Seekr.\n"
        )
        html_body = (
            "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
            "max-width: 520px; margin: 0 auto; color: #111827;'>"
            f"<p>Hi {safe_recipient},</p>"
            f"<p>AI CV screening failed for <strong>{safe_applicant}</strong> "
            f"for <strong>{safe_job}</strong>.</p>"
            f"<p><strong>Reason:</strong> {html.escape(reason_text)}</p>"
            "<p>The application has been moved to manual review, and you can retry screening.</p>"
            "</div>"
        )

    return EmailMessage(to=to, subject=subject, body=body, html_body=html_body)


def build_application_status_email(
    *,
    to: str,
    recipient_name: str,
    job_title: str,
    organisation_name: str,
    event_type: str,
    new_status: str | None = None,
    reason: str | None = None,
) -> EmailMessage:
    safe_recipient = html.escape(recipient_name)
    safe_job = html.escape(job_title)
    safe_org = html.escape(organisation_name)

    if event_type == "application_submitted":
        subject = f"Application received: {job_title} — {organisation_name}"
        intro = (
            f"We received your application for {job_title} at {organisation_name}. "
            "You can track its progress anytime in Seekr."
        )
    elif event_type == "new_application_received":
        subject = f"New application: {job_title}"
        intro = (
            f"A new candidate applied for {job_title} at {organisation_name}. "
            "Open Seekr to review the application."
        )
    elif event_type == "application_shortlisted":
        subject = f"Application shortlisted: {job_title} — {organisation_name}"
        intro = (
            f"Great news — your application for {job_title} at {organisation_name} "
            "has been shortlisted!"
        )
    elif event_type == "application_rejected":
        subject = f"Update on your application: {job_title} — {organisation_name}"
        intro = (
            f"Thank you for applying for {job_title} at {organisation_name}. "
            "Unfortunately, the hiring team will not be moving forward with your application."
        )
    else:
        status_label = (new_status or "updated").replace("_", " ").title()
        subject = f"Application status updated: {job_title} — {organisation_name}"
        intro = (
            f"Your application status for {job_title} at {organisation_name} "
            f"has been updated to {status_label}."
        )

    lines = [f"Hi {recipient_name},", "", intro]
    if reason:
        lines.extend(["", f"Note: {reason}"])
    body = "\n".join(lines) + "\n"

    reason_html = f"<p><strong>Note:</strong> {html.escape(reason)}</p>" if reason else ""
    html_body = (
        "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
        "max-width: 520px; margin: 0 auto; color: #111827;'>"
        f"<p>Hi {safe_recipient},</p>"
        f"<p>{html.escape(intro)}</p>"
        f"{reason_html}"
        f"<p style='color: #6b7280; font-size: 13px;'>{safe_job} · {safe_org}</p>"
        "</div>"
    )
    return EmailMessage(to=to, subject=subject, body=body, html_body=html_body)


def build_organisation_status_email(
    *,
    to: str,
    recipient_name: str,
    organisation_name: str,
    status: str,
    reason: str | None = None,
    paused_jobs_count: int = 0,
) -> EmailMessage:
    safe_recipient = html.escape(recipient_name)
    safe_org = html.escape(organisation_name)

    if status == "verified":
        subject = f"Organisation verified: {organisation_name}"
        intro = (
            f"Your organisation '{organisation_name}' has been verified on Seekr. "
            "You can now publish job vacancies."
        )
    else:
        subject = f"Organisation suspended: {organisation_name}"
        intro = f"Your organisation '{organisation_name}' has been suspended on Seekr."
        if paused_jobs_count > 0:
            intro += f" {paused_jobs_count} published job(s) were automatically paused."

    lines = [f"Hi {recipient_name},", "", intro]
    if reason:
        lines.extend(["", f"Reason: {reason}"])
    body = "\n".join(lines) + "\n"

    reason_html = f"<p><strong>Reason:</strong> {html.escape(reason)}</p>" if reason else ""
    html_body = (
        "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
        "max-width: 520px; margin: 0 auto; color: #111827;'>"
        f"<p>Hi {safe_recipient},</p>"
        f"<p>{html.escape(intro)}</p>"
        f"{reason_html}"
        f"<p style='color: #6b7280; font-size: 13px;'>Seekr Platform Team · {safe_org}</p>"
        "</div>"
    )
    return EmailMessage(to=to, subject=subject, body=body, html_body=html_body)


def build_interview_email(
    *,
    to: str,
    recipient_name: str,
    action: str,
    job_title: str,
    organisation_name: str,
    interview_type: str,
    scheduled_at_iso: str,
    duration_minutes: int,
    location_or_link: str | None = None,
    instructions: str | None = None,
    cancellation_reason: str | None = None,
) -> EmailMessage:
    safe_recipient = html.escape(recipient_name)
    safe_job = html.escape(job_title)
    safe_org = html.escape(organisation_name)
    safe_type = html.escape(interview_type.replace("_", " ").title())
    safe_time = html.escape(scheduled_at_iso)

    action_labels = {
        "scheduled": "Interview scheduled",
        "rescheduled": "Interview rescheduled",
        "cancelled": "Interview cancelled",
    }
    heading = action_labels.get(action, "Interview update")
    subject = f"{heading}: {job_title} — {organisation_name}"

    lines = [
        f"Hi {recipient_name},",
        "",
        (
            f"Your {interview_type} interview for {job_title} "
            f"at {organisation_name} has been {action}."
        ),
        f"Time (UTC): {scheduled_at_iso}",
        f"Duration: {duration_minutes} minutes",
    ]
    if action != "cancelled" and location_or_link:
        lines.append(f"Location / Link: {location_or_link}")
    if action != "cancelled" and instructions:
        lines.append(f"Instructions: {instructions}")
    if action == "cancelled" and cancellation_reason:
        lines.append(f"Reason: {cancellation_reason}")
    body = "\n".join(lines) + "\n"

    extra_html = ""
    if action != "cancelled" and location_or_link:
        extra_html += f"<br/><strong>Location / Link:</strong> {html.escape(location_or_link)}"
    if action != "cancelled" and instructions:
        extra_html += f"<br/><strong>Instructions:</strong> {html.escape(instructions)}"
    if action == "cancelled" and cancellation_reason:
        extra_html += f"<br/><strong>Reason:</strong> {html.escape(cancellation_reason)}"

    html_body = (
        "<div style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; "
        "max-width: 520px; margin: 0 auto; color: #111827;'>"
        f"<p>Hi {safe_recipient},</p>"
        f"<p>Your {safe_type} interview for <strong>{safe_job}</strong> "
        f"at <strong>{safe_org}</strong> has been <strong>{html.escape(action)}</strong>.</p>"
        f"<p><strong>Time (UTC):</strong> {safe_time}"
        f"<br/><strong>Duration:</strong> {duration_minutes} minutes"
        f"{extra_html}</p>"
        "</div>"
    )
    return EmailMessage(to=to, subject=subject, body=body, html_body=html_body)
