import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from applicants.models import ApplicantProfile, Resume
from applications.models import Application, ApplicationStatus
from conftest import CapturingMailer
from core.database import utcnow
from integrations.google_calendar import CalendarEventResult
from jobs.models import EmploymentType, Job, JobStatus
from notifications.models import Notification
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)


def _register_user(client: TestClient, email: str, full_name: str) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": full_name},
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["user"]["id"],
    )


def _seed_org_and_application(
    client: TestClient,
    db: Session,
    *,
    app_status: ApplicationStatus = ApplicationStatus.SHORTLISTED,
) -> dict:
    owner_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": f"owner-{uuid.uuid4().hex[:6]}@acme.com",
            "password": "Password123!",
            "full_name": "Owner",
            "organisation_name": "Interview Org",
        },
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_resp['tokens']['access_token']}"}
    owner_id = uuid.UUID(owner_resp["user"]["id"])
    org_id = uuid.UUID(owner_resp["organisation"]["organisation_id"])
    org = db.get(Organisation, org_id)
    assert org is not None
    org.status = OrganisationStatus.VERIFIED

    int_headers, int_user_id = _register_user(
        client, f"int-{uuid.uuid4().hex[:6]}@acme.com", "Inter Viewer"
    )
    int_member = OrganisationMember(
        organisation_id=org_id,
        user_id=uuid.UUID(int_user_id),
        role=OrganisationRole.INTERVIEWER,
        is_active=True,
    )
    db.add(int_member)

    other_int_headers, other_int_user_id = _register_user(
        client, f"other-{uuid.uuid4().hex[:6]}@acme.com", "Other Member"
    )
    other_member = OrganisationMember(
        organisation_id=org_id,
        user_id=uuid.UUID(other_int_user_id),
        role=OrganisationRole.INTERVIEWER,
        is_active=True,
    )
    db.add(other_member)

    app_headers, app_user_id = _register_user(
        client, f"cand-{uuid.uuid4().hex[:6]}@example.com", "Ada Candidate"
    )
    profile = db.scalar(
        select(ApplicantProfile).where(ApplicantProfile.user_id == uuid.UUID(app_user_id))
    )
    assert profile is not None

    job = Job(
        organisation_id=org_id,
        created_by_user_id=owner_id,
        title="Backend Engineer",
        description="Build APIs",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
    )
    db.add(job)
    db.flush()

    resume = Resume(
        applicant_profile_id=profile.id,
        title="CV",
        original_filename="cv.pdf",
        storage_key=f"test/resumes/{uuid.uuid4()}.pdf",
        content_type="application/pdf",
        file_size_bytes=123,
        checksum_sha256="abc",
        version=1,
    )
    db.add(resume)
    db.flush()

    application = Application(
        job_id=job.id,
        applicant_profile_id=profile.id,
        resume_id=resume.id,
        status=app_status,
        ai_consent=False,
    )
    db.add(application)
    db.commit()

    return {
        "org_id": str(org_id),
        "owner_headers": owner_headers,
        "owner_id": owner_id,
        "int_headers": int_headers,
        "int_member_id": str(int_member.id),
        "other_int_headers": other_int_headers,
        "other_member_id": str(other_member.id),
        "app_headers": app_headers,
        "app_user_id": uuid.UUID(app_user_id),
        "application_id": str(application.id),
    }


def test_scheduling_requires_shortlisted_not_awaiting_review(
    client: TestClient,
    test_db_session: Session,
) -> None:
    ctx = _seed_org_and_application(
        client, test_db_session, app_status=ApplicationStatus.AWAITING_RECRUITER_REVIEW
    )
    resp = client.post(
        f"/api/organisations/{ctx['org_id']}/applications/{ctx['application_id']}/interviews/new",
        headers=ctx["owner_headers"],
        json={
            "interview_type": "video",
            "scheduled_at": (utcnow() + timedelta(days=2)).isoformat(),
            "duration_minutes": 45,
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_APPLICATION_STATUS"


def test_interview_full_lifecycle_google_meet_fallback_feedback_and_privacy(
    client: TestClient,
    test_db_session: Session,
    mailer: CapturingMailer,
) -> None:
    ctx = _seed_org_and_application(client, test_db_session)
    org_id = ctx["org_id"]
    app_id = ctx["application_id"]
    future_1 = (utcnow() + timedelta(days=2)).isoformat()
    future_2 = (utcnow() + timedelta(days=3)).isoformat()

    # 1. Google NOT connected -> still succeeds with manual link (non-blocking).
    manual = client.post(
        f"/api/organisations/{org_id}/applications/{app_id}/interviews/new",
        headers=ctx["owner_headers"],
        json={
            "interview_type": "video",
            "scheduled_at": future_1,
            "duration_minutes": 45,
            "location_or_link": "https://zoom.us/j/manual123",
            "instructions": "Join 5 min early",
            "interviewer_member_ids": [ctx["int_member_id"]],
        },
    )
    assert manual.status_code == 201, manual.text
    iv_manual = manual.json()
    assert iv_manual["google_sync_status"] == "not_connected"
    assert iv_manual["location_or_link"] == "https://zoom.us/j/manual123"

    # Application transitioned to interview_scheduled.
    app_row = test_db_session.get(Application, uuid.UUID(app_id))
    assert app_row is not None and app_row.status == ApplicationStatus.INTERVIEW_SCHEDULED

    # Applicant sees interview without internal feedback or sync errors.
    app_view = client.get(
        f"/api/applicants/me/interviews/{iv_manual['id']}/detail",
        headers=ctx["app_headers"],
    )
    assert app_view.status_code == 200
    assert "google_sync_error" not in app_view.json()
    assert "interviewers" not in app_view.json()

    # In-app notifications & Brevo emails sent to applicant + interviewer.
    notes = test_db_session.scalars(
        select(Notification).where(Notification.event_type == "interview_scheduled")
    ).all()
    assert len(notes) == 2
    assert len(mailer.messages) == 2

    # 2. Assigned interviewer sees interview; unassigned interviewer is blocked.
    assert (
        client.get(
            f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/detail",
            headers=ctx["int_headers"],
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/detail",
            headers=ctx["other_int_headers"],
        ).status_code
        == 403
    )

    # Unassigned cannot submit feedback; assigned submits ONCE (immutable).
    assert (
        client.post(
            f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/submit-feedback",
            headers=ctx["other_int_headers"],
            json={"rating": 4, "recommendation": "yes"},
        ).status_code
        == 403
    )
    fb = client.post(
        f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/submit-feedback",
        headers=ctx["int_headers"],
        json={
            "rating": 5,
            "recommendation": "strong_yes",
            "strengths": "Great architecture skills",
        },
    )
    assert fb.status_code == 201
    dup_fb = client.post(
        f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/submit-feedback",
        headers=ctx["int_headers"],
        json={"rating": 2, "recommendation": "no"},
    )
    assert dup_fb.status_code == 409
    assert dup_fb.json()["error"]["code"] == "FEEDBACK_ALREADY_SUBMITTED"

    # Cancel last active interview -> reverts application to interview_pending.
    cancelled = client.post(
        f"/api/organisations/{org_id}/interviews/{iv_manual['id']}/cancel",
        headers=ctx["owner_headers"],
        json={"reason": "Panel unavailable"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    test_db_session.refresh(app_row)
    assert app_row.status == ApplicationStatus.INTERVIEW_PENDING

    # 3. Google connected -> auto Meet link created, rescheduled, and completed.
    mock_event = CalendarEventResult(
        event_id="gcal-evt-99",
        calendar_id="primary",
        meet_link="https://meet.google.com/xyz-uvwx-rst",
    )
    with (
        patch(
            "interviews.service.google_oauth.get_valid_credentials",
            return_value=(MagicMock(), "primary"),
        ),
        patch(
            "interviews.service.google_calendar.create_meet_event",
            return_value=mock_event,
        ) as mock_create,
        patch(
            "interviews.service.google_calendar.update_meet_event",
            return_value=mock_event,
        ) as mock_update,
        patch("interviews.service.google_calendar.delete_meet_event") as mock_delete,
    ):
        synced = client.post(
            f"/api/organisations/{org_id}/applications/{app_id}/interviews/new",
            headers=ctx["owner_headers"],
            json={
                "interview_type": "video",
                "scheduled_at": future_1,
                "duration_minutes": 60,
                "interviewer_member_ids": [ctx["int_member_id"]],
            },
        )
        assert synced.status_code == 201
        iv_id = synced.json()["id"]
        assert synced.json()["google_sync_status"] == "synced"
        assert synced.json()["google_meet_link"] == "https://meet.google.com/xyz-uvwx-rst"
        assert synced.json()["location_or_link"] == "https://meet.google.com/xyz-uvwx-rst"
        mock_create.assert_called_once()

        rescheduled = client.patch(
            f"/api/organisations/{org_id}/interviews/{iv_id}/reschedule",
            headers=ctx["owner_headers"],
            json={"scheduled_at": future_2, "duration_minutes": 30},
        )
        assert rescheduled.status_code == 200
        assert rescheduled.json()["status"] == "rescheduled"
        mock_update.assert_called_once()

        completed = client.patch(
            f"/api/organisations/{org_id}/interviews/{iv_id}/status",
            headers=ctx["owner_headers"],
            json={"status": "completed"},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "completed"
        test_db_session.refresh(app_row)
        assert app_row.status == ApplicationStatus.INTERVIEW_COMPLETED
        mock_delete.assert_not_called()

    # 4. Cross-org interviewer rejected.
    other_org_user = User(email="outsider@other.com", password_hash="x", full_name="Out")
    other_org = Organisation(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}")
    test_db_session.add_all([other_org_user, other_org])
    test_db_session.flush()
    outsider_member = OrganisationMember(
        organisation_id=other_org.id,
        user_id=other_org_user.id,
        role=OrganisationRole.INTERVIEWER,
    )
    test_db_session.add(outsider_member)
    test_db_session.commit()

    bad_assign = client.post(
        f"/api/organisations/{org_id}/applications/{app_id}/interviews/new",
        headers=ctx["owner_headers"],
        json={
            "interview_type": "physical",
            "scheduled_at": future_2,
            "interviewer_member_ids": [str(outsider_member.id)],
        },
    )
    assert bad_assign.status_code == 400
    assert bad_assign.json()["error"]["code"] == "INVALID_INTERVIEWER"


def test_google_api_failure_never_blocks_scheduling(
    client: TestClient,
    test_db_session: Session,
) -> None:
    ctx = _seed_org_and_application(client, test_db_session)
    with (
        patch(
            "interviews.service.google_oauth.get_valid_credentials",
            return_value=(MagicMock(), "primary"),
        ),
        patch(
            "interviews.service.google_calendar.create_meet_event",
            side_effect=RuntimeError("Google 503"),
        ),
    ):
        resp = client.post(
            f"/api/organisations/{ctx['org_id']}/applications/{ctx['application_id']}/interviews/new",
            headers=ctx["owner_headers"],
            json={
                "interview_type": "video",
                "scheduled_at": (utcnow() + timedelta(days=2)).isoformat(),
                "location_or_link": "https://fallback.example.com/room",
            },
        )
    assert resp.status_code == 201
    assert resp.json()["google_sync_status"] == "failed"
    assert resp.json()["google_sync_error"] is not None
    assert resp.json()["location_or_link"] == "https://fallback.example.com/room"
