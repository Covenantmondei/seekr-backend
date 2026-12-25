import uuid
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from applicants.models import ApplicantProfile, Resume
from applications.models import ApplicationStatus
from applications.schemas import ApplicationCreateRequest
from applications.service import submit_application, update_org_application_status
from conftest import CapturingMailer
from core.email import EmailMessage
from jobs.models import EmploymentType, Job, JobStatus
from notifications.models import Notification
from notifications.service import dispatch_email
from notifications.tasks import send_email_task
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)


def _register_user(
    client: TestClient, email: str, full_name: str
) -> tuple[dict[str, str], uuid.UUID]:
    resp = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": full_name},
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        uuid.UUID(data["user"]["id"]),
    )


def test_notifications_list_unread_mark_read_and_isolation(
    client: TestClient,
    test_db_session: Session,
) -> None:
    ada_headers, ada_id = _register_user(client, "ada@notif.com", "Ada")
    bob_headers, bob_id = _register_user(client, "bob@notif.com", "Bob")

    n1 = Notification(user_id=ada_id, event_type="test", title="One", body="First")
    n2 = Notification(user_id=ada_id, event_type="test", title="Two", body="Second")
    n3 = Notification(user_id=bob_id, event_type="test", title="Bob", body="Private")
    test_db_session.add_all([n1, n2, n3])
    test_db_session.commit()

    assert client.get("/api/notifications/unread-count", headers=ada_headers).json() == {
        "unread_count": 2
    }

    listed = client.get("/api/notifications/all", headers=ada_headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert listed.json()["unread_count"] == 2

    # Bob cannot mark Ada's notification as read.
    assert client.patch(f"/api/notifications/{n1.id}/read", headers=bob_headers).status_code == 404

    # Ada marks one read -> unread_only shrinks to 1.
    marked = client.patch(f"/api/notifications/{n1.id}/read", headers=ada_headers)
    assert marked.status_code == 200
    assert marked.json()["read_at"] is not None

    unread = client.get("/api/notifications/all?unread_only=true", headers=ada_headers).json()
    assert unread["total"] == 1
    assert unread["unread_count"] == 1

    # Mark all read.
    all_read = client.post("/api/notifications/read-all", headers=ada_headers)
    assert all_read.status_code == 200
    assert all_read.json() == {"updated_count": 1}
    assert client.get("/api/notifications/unread-count", headers=ada_headers).json() == {
        "unread_count": 0
    }


def test_application_notification_triggers(
    test_db_session: Session,
    mailer: CapturingMailer,
) -> None:
    owner = User(email="owner@triggers.com", password_hash="x", full_name="Owner")
    cand = User(email="cand@triggers.com", password_hash="x", full_name="Candidate")
    test_db_session.add_all([owner, cand])
    test_db_session.flush()

    org = Organisation(
        name="Trigger Org",
        slug=f"trigger-org-{uuid.uuid4().hex[:6]}",
        status=OrganisationStatus.VERIFIED,
    )
    test_db_session.add(org)
    test_db_session.flush()
    test_db_session.add(
        OrganisationMember(organisation_id=org.id, user_id=owner.id, role=OrganisationRole.OWNER)
    )
    profile = ApplicantProfile(user_id=cand.id)
    test_db_session.add(profile)
    test_db_session.flush()

    job = Job(
        organisation_id=org.id,
        created_by_user_id=owner.id,
        title="Python Dev",
        description="APIs",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
        ai_screening_enabled=False,
    )
    resume = Resume(
        applicant_profile_id=profile.id,
        title="CV",
        original_filename="cv.pdf",
        storage_key=f"test/{uuid.uuid4()}.pdf",
        content_type="application/pdf",
        file_size_bytes=100,
        checksum_sha256="hash",
        version=1,
    )
    test_db_session.add_all([job, resume])
    test_db_session.commit()

    app_detail = submit_application(
        test_db_session,
        profile,
        job.id,
        ApplicationCreateRequest(resume_id=resume.id, ai_consent=False),
        mailer=mailer,
    )
    assert app_detail.status == ApplicationStatus.AWAITING_RECRUITER_REVIEW

    # Applicant got submitted notification, owner got new_application_received.
    cand_events = [
        n.event_type
        for n in test_db_session.scalars(
            select(Notification).where(Notification.user_id == cand.id)
        ).all()
    ]
    owner_events = [
        n.event_type
        for n in test_db_session.scalars(
            select(Notification).where(Notification.user_id == owner.id)
        ).all()
    ]
    assert "application_submitted" in cand_events
    assert "new_application_received" in owner_events
    assert len(mailer.messages) == 2

    # Shortlist -> interview_pending -> rejected all notify applicant.
    update_org_application_status(
        test_db_session,
        org.id,
        app_detail.id,
        owner.id,
        to_status=ApplicationStatus.SHORTLISTED,
        reason="Strong profile",
        mailer=mailer,
    )
    update_org_application_status(
        test_db_session,
        org.id,
        app_detail.id,
        owner.id,
        to_status=ApplicationStatus.INTERVIEW_PENDING,
        reason="Preparing panel",
        mailer=mailer,
    )
    update_org_application_status(
        test_db_session,
        org.id,
        app_detail.id,
        owner.id,
        to_status=ApplicationStatus.REJECTED,
        reason="Position filled",
        mailer=mailer,
    )

    cand_events = [
        n.event_type
        for n in test_db_session.scalars(
            select(Notification).where(Notification.user_id == cand.id)
        ).all()
    ]
    assert "application_shortlisted" in cand_events
    assert "application_status_changed" in cand_events
    assert "application_rejected" in cand_events
    assert len(mailer.messages) == 5


def test_background_email_dispatch_and_task() -> None:
    mock_sender = MagicMock()
    with patch("notifications.tasks.get_email_sender", return_value=mock_sender):
        result = send_email_task.run("a@b.com", "Subj", "Body", "<p>Body</p>")
    assert result == {"status": "sent", "to": "a@b.com"}
    mock_sender.send.assert_called_once()

    with (
        patch("notifications.service.get_settings") as mock_settings,
        patch("notifications.tasks.send_email_task.delay") as mock_delay,
    ):
        mock_settings.return_value.redis_url = "rediss://default:pw@host:6379"
        mock_settings.return_value.celery_task_always_eager = False
        dispatch_email(
            EmailMessage(to="x@y.com", subject="Hi", body="Hello", html_body="<p>Hi</p>")
        )
    mock_delay.assert_called_once_with("x@y.com", "Hi", "Hello", "<p>Hi</p>")
