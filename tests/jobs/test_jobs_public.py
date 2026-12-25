import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from organisations.models import Organisation, OrganisationStatus


def _create_verified_org_and_job(
    client: TestClient,
    db: Session,
    email: str,
    org_name: str,
    job_payload: dict,
    *,
    publish: bool = True,
    verified: bool = True,
) -> tuple[str, str]:
    reg = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": "Owner",
            "organisation_name": org_name,
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['tokens']['access_token']}"}
    org_id = reg["organisation"]["organisation_id"]
    if verified:
        org = db.get(Organisation, uuid.UUID(org_id))
        assert org is not None
        org.status = OrganisationStatus.VERIFIED
        db.commit()

    job = client.post(
        f"/api/organisations/{org_id}/jobs/new", headers=headers, json=job_payload
    ).json()
    if publish and verified:
        pub = client.post(f"/api/organisations/{org_id}/jobs/{job['id']}/publish", headers=headers)
        assert pub.status_code == 200
    return org_id, job["id"]


def test_public_job_listing_search_filters_and_privacy(
    client: TestClient,
    test_db_session: Session,
) -> None:
    org_a_id, python_job_id = _create_verified_org_and_job(
        client,
        test_db_session,
        "a@example.com",
        "Python Studio",
        {
            "title": "Senior FastAPI Engineer",
            "description": "Build cloud APIs with Python and SQLAlchemy.",
            "employment_type": "full_time",
            "location": "London, UK",
            "is_remote": True,
            "required_skills": ["Python", "FastAPI"],
            "preferred_skills": ["Docker"],
            "screening_criteria": {"min_years_experience": 5},
        },
    )
    _create_verified_org_and_job(
        client,
        test_db_session,
        "b@example.com",
        "Mobile Co",
        {
            "title": "iOS Developer",
            "description": "Build consumer SwiftUI apps.",
            "employment_type": "contract",
            "location": "New York, US",
            "is_remote": False,
            "required_skills": ["Swift"],
        },
    )
    # Draft job must stay hidden.
    _, draft_id = _create_verified_org_and_job(
        client,
        test_db_session,
        "c@example.com",
        "Draft Co",
        {
            "title": "Hidden Draft Role",
            "description": "Should never appear in public search.",
            "employment_type": "full_time",
        },
        publish=False,
    )

    all_jobs = client.get("/api/jobs")
    assert all_jobs.status_code == 200
    body = all_jobs.json()
    assert body["total"] == 2
    assert draft_id not in {item["id"] for item in body["items"]}

    # Search, remote, employment_type, skill, location, organisation_id filters
    assert client.get("/api/jobs?q=FastAPI").json()["total"] == 1
    assert client.get("/api/jobs?is_remote=true").json()["total"] == 1
    assert client.get("/api/jobs?employment_type=contract").json()["total"] == 1
    assert client.get("/api/jobs?skill=docker").json()["total"] == 1
    assert client.get("/api/jobs?location=York").json()["total"] == 1
    assert client.get(f"/api/jobs?organisation_id={org_a_id}").json()["total"] == 1

    # Public detail excludes internal fields.
    detail = client.get(f"/api/jobs/{python_job_id}")
    assert detail.status_code == 200
    assert "screening_criteria" not in detail.json()
    assert "created_by_user_id" not in detail.json()
    assert client.get(f"/api/jobs/{draft_id}").status_code == 404

    # Skills autocomplete works.
    skills = client.get("/api/skills?q=fast")
    assert skills.status_code == 200
    assert [s["name"] for s in skills.json()] == ["fastapi"]

    # OpenAPI auth check: public endpoints have no security; org endpoints use PermissionAuth.
    paths = client.get("/openapi.json").json()["paths"]
    assert "security" not in paths["/api/jobs"]["get"]
    assert paths["/api/organisations/{org_id}/jobs/new"]["post"]["security"] == [
        {"PermissionAuth": []}
    ]
    assert paths["/api/organisations/new"]["post"]["security"] == [{"HttpJwtAuth": []}]
