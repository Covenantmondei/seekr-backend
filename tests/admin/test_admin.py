import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from jobs.models import EmploymentType, Job, JobStatus
from notifications.models import Notification


def _register_org(client: TestClient, email: str, org_name: str) -> tuple[dict[str, str], str, str]:
    resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": f"{org_name} Owner",
            "organisation_name": org_name,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["user"]["id"],
        data["organisation"]["organisation_id"],
    )


def test_admin_only_verify_and_suspend_pauses_published_jobs(
    client: TestClient,
    test_db_session: Session,
) -> None:
    admin_headers, admin_user_id, _ = _register_org(client, "admin@seekr.com", "Admin HQ")
    _owner_headers, owner_user_id, org_id = _register_org(client, "owner@acme.com", "Acme Co")

    # Non-admin blocked.
    assert client.get("/api/admin/organisations/all", headers=admin_headers).status_code == 403
    assert (
        client.post(f"/api/admin/organisations/{org_id}/verify", headers=admin_headers).status_code
        == 403
    )

    # Promote platform admin.
    admin_user = test_db_session.get(User, uuid.UUID(admin_user_id))
    assert admin_user is not None
    admin_user.is_platform_admin = True
    test_db_session.commit()

    # List & filter.
    listed = client.get("/api/admin/organisations/all?status=pending&q=Acme", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["owner_emails"] == ["owner@acme.com"]

    # Verify org -> notifies owner.
    verified = client.post(f"/api/admin/organisations/{org_id}/verify", headers=admin_headers)
    assert verified.status_code == 200
    assert verified.json()["status"] == "verified"
    assert verified.json()["verified_at"] is not None

    # Seed published, draft, and closed jobs.
    pub_job = Job(
        organisation_id=uuid.UUID(org_id),
        title="Published Role",
        description="Live role",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
    )
    draft_job = Job(
        organisation_id=uuid.UUID(org_id),
        title="Draft Role",
        description="Not live yet",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.DRAFT,
    )
    closed_job = Job(
        organisation_id=uuid.UUID(org_id),
        title="Closed Role",
        description="Already closed",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.CLOSED,
    )
    test_db_session.add_all([pub_job, draft_job, closed_job])
    test_db_session.commit()

    assert client.get("/api/jobs").json()["total"] == 1

    # Suspend org -> pauses ONLY published jobs, keeps draft/closed untouched, hides from /api/jobs.
    suspended = client.post(
        f"/api/admin/organisations/{org_id}/suspend",
        headers=admin_headers,
        json={"reason": "Policy violation"},
    )
    assert suspended.status_code == 200
    assert suspended.json()["status"] == "suspended"
    assert suspended.json()["suspension_reason"] == "Policy violation"
    assert suspended.json()["paused_jobs_count"] == 1

    test_db_session.refresh(pub_job)
    test_db_session.refresh(draft_job)
    test_db_session.refresh(closed_job)
    assert pub_job.status == JobStatus.PAUSED
    assert draft_job.status == JobStatus.DRAFT
    assert closed_job.status == JobStatus.CLOSED
    assert client.get("/api/jobs").json()["total"] == 0

    owner_events = [
        n.event_type
        for n in test_db_session.scalars(
            select(Notification).where(Notification.user_id == uuid.UUID(owner_user_id))
        ).all()
    ]
    assert owner_events == ["organisation_verified", "organisation_suspended"]
