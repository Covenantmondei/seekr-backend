import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from conftest import CapturingMailer
from core.database import utcnow
from jobs.models import Job
from organisations.models import Organisation, OrganisationStatus


def _register_org(client: TestClient, email: str = "owner@acme.com") -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": "Org Owner",
            "organisation_name": "Acme Tech",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["organisation"]["organisation_id"],
    )


def _set_org_status(db: Session, org_id: str, status: OrganisationStatus) -> None:
    org = db.get(Organisation, uuid.UUID(org_id))
    assert org is not None
    org.status = status
    db.commit()


def test_job_crud_skills_screening_and_publish_guards(
    client: TestClient,
    test_db_session: Session,
) -> None:
    headers, org_id = _register_org(client)

    # Create draft job with required + preferred skills (mixed case + overlap).
    created = client.post(
        f"/api/organisations/{org_id}/jobs/new",
        headers=headers,
        json={
            "title": "Backend Engineer",
            "description": "Build reliable recruitment platform APIs in Python.",
            "employment_type": "full_time",
            "salary_min": "60000",
            "salary_max": "90000",
            "salary_currency": "usd",
            "location": "London",
            "is_remote": True,
            "required_skills": ["Python", "FastAPI"],
            "preferred_skills": ["python", "Docker"],
            "ai_screening_enabled": True,
            "screening_criteria": {"min_years_experience": 3, "focus_areas": ["APIs"]},
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()
    job_id = job["id"]
    assert job["status"] == "draft"
    assert job["salary_currency"] == "USD"
    # Overlapping skill "Python" stays required only.
    assert [s["name"] for s in job["required_skills"]] == ["fastapi", "python"]
    assert [s["name"] for s in job["preferred_skills"]] == ["docker"]

    # Unverified (pending) org cannot publish.
    blocked_pending = client.post(
        f"/api/organisations/{org_id}/jobs/{job_id}/publish",
        headers=headers,
    )
    assert blocked_pending.status_code == 403
    assert blocked_pending.json()["error"]["code"] == "ORG_NOT_VERIFIED"

    # Suspended org cannot publish.
    _set_org_status(test_db_session, org_id, OrganisationStatus.SUSPENDED)
    blocked_suspended = client.post(
        f"/api/organisations/{org_id}/jobs/{job_id}/publish",
        headers=headers,
    )
    assert blocked_suspended.status_code == 403
    assert blocked_suspended.json()["error"]["code"] == "ORG_SUSPENDED"

    # Verified org can publish -> pause -> publish -> close.
    _set_org_status(test_db_session, org_id, OrganisationStatus.VERIFIED)
    published = client.post(f"/api/organisations/{org_id}/jobs/{job_id}/publish", headers=headers)
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert published.json()["published_at"] is not None

    paused = client.post(f"/api/organisations/{org_id}/jobs/{job_id}/pause", headers=headers)
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    republished = client.post(f"/api/organisations/{org_id}/jobs/{job_id}/publish", headers=headers)
    assert republished.status_code == 200
    assert republished.json()["status"] == "published"

    # Update screening config & edit skills.
    screening = client.put(
        f"/api/organisations/{org_id}/jobs/{job_id}/screening",
        headers=headers,
        json={"ai_screening_enabled": False, "screening_criteria": None},
    )
    assert screening.status_code == 200
    assert screening.json()["ai_screening_enabled"] is False
    assert screening.json()["screening_criteria"] is None

    edited = client.patch(
        f"/api/organisations/{org_id}/jobs/{job_id}/update",
        headers=headers,
        json={"salary_min": "100000"},
    )
    assert edited.status_code == 400
    assert edited.json()["error"]["code"] == "INVALID_SALARY_RANGE"

    closed = client.post(f"/api/organisations/{org_id}/jobs/{job_id}/close", headers=headers)
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    # Closed is terminal.
    assert (
        client.post(
            f"/api/organisations/{org_id}/jobs/{job_id}/publish", headers=headers
        ).status_code
        == 400
    )

    # Soft delete hides from org listing.
    deleted = client.delete(f"/api/organisations/{org_id}/jobs/{job_id}", headers=headers)
    assert deleted.status_code == 200
    assert (
        client.get(f"/api/organisations/{org_id}/jobs/{job_id}/detail", headers=headers).status_code
        == 404
    )


def test_interviewer_cannot_mutate_jobs_and_deadline_autoclose(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    owner_headers, org_id = _register_org(client)
    _set_org_status(test_db_session, org_id, OrganisationStatus.VERIFIED)

    inv = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "int@acme.com", "role": "interviewer"},
    )
    assert inv.status_code == 201
    token = mailer.extract_last_token(to="int@acme.com")
    int_headers = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/register/applicant",
                json={
                    "email": "int@acme.com",
                    "password": "Password123!",
                    "full_name": "Inter View",
                },
            ).json()["tokens"]["access_token"]
        )
    }
    assert (
        client.post(
            "/api/organisations/invitations/accept",
            headers=int_headers,
            json={"token": token},
        ).status_code
        == 200
    )

    # Interviewer cannot create job.
    denied = client.post(
        f"/api/organisations/{org_id}/jobs/new",
        headers=int_headers,
        json={
            "title": "Blocked Job",
            "description": "Should not be created by interviewer.",
            "employment_type": "full_time",
        },
    )
    assert denied.status_code == 403

    future_deadline = (utcnow() + timedelta(days=5)).isoformat()
    created = client.post(
        f"/api/organisations/{org_id}/jobs/new",
        headers=owner_headers,
        json={
            "title": "Deadline Role",
            "description": "Role that will automatically close after deadline.",
            "employment_type": "contract",
            "application_deadline": future_deadline,
        },
    )
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert (
        client.post(
            f"/api/organisations/{org_id}/jobs/{job_id}/publish", headers=owner_headers
        ).status_code
        == 200
    )

    # Interviewer can read org jobs.
    assert (
        client.get(
            f"/api/organisations/{org_id}/jobs/{job_id}/detail", headers=int_headers
        ).status_code
        == 200
    )

    # Move deadline to past -> reading auto-closes it.
    job_row = test_db_session.scalar(select(Job).where(Job.id == uuid.UUID(job_id)))
    assert job_row is not None
    job_row.application_deadline = utcnow() - timedelta(minutes=1)
    test_db_session.commit()

    fetched = client.get(f"/api/organisations/{org_id}/jobs/{job_id}/detail", headers=owner_headers)
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "closed"
    assert fetched.json()["closed_at"] is not None
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
