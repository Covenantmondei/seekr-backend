from fastapi.testclient import TestClient


def _register_applicant(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": "Applicant User"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def test_profile_and_career_sections_crud_with_isolation(client: TestClient) -> None:
    ada = _register_applicant(client, "ada@example.com")
    bob = _register_applicant(client, "bob@example.com")

    # Org owner can lazily create an applicant profile.
    owner_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "owner@example.com",
            "password": "Password123!",
            "full_name": "Owner",
            "organisation_name": "Acme",
        },
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_resp['tokens']['access_token']}"}
    assert client.get("/api/applicants/me/profile", headers=owner_headers).status_code == 403
    assert client.post("/api/applicants/me/new", headers=owner_headers).status_code == 201
    assert client.post("/api/applicants/me/new", headers=owner_headers).status_code == 409

    # Update profile summary.
    updated = client.patch(
        "/api/applicants/me/update",
        headers=ada,
        json={"headline": "Python Engineer", "years_of_experience": 5, "location": "London"},
    )
    assert updated.status_code == 200
    assert updated.json()["headline"] == "Python Engineer"

    # Education validation + CRUD.
    bad_edu = client.post(
        "/api/applicants/me/education/add",
        headers=ada,
        json={
            "institution": "University",
            "degree": "BSc",
            "start_date": "2020-01-01",
            "end_date": "2019-01-01",
        },
    )
    assert bad_edu.status_code == 422

    edu = client.post(
        "/api/applicants/me/education/add",
        headers=ada,
        json={
            "institution": "Oxford",
            "degree": "BSc Computer Science",
            "start_date": "2016-10-01",
            "end_date": "2019-06-01",
        },
    )
    assert edu.status_code == 201
    edu_id = edu.json()["id"]

    # Bob cannot modify or delete Ada's education entry.
    assert (
        client.patch(
            f"/api/applicants/me/education/{edu_id}/update",
            headers=bob,
            json={"grade": "First"},
        ).status_code
        == 404
    )
    assert (
        client.delete(f"/api/applicants/me/education/{edu_id}/del", headers=bob).status_code == 404
    )

    # Work experience with is_current clears end_date.
    exp = client.post(
        "/api/applicants/me/work-experiences/add",
        headers=ada,
        json={
            "company": "Seekr",
            "title": "Backend Engineer",
            "start_date": "2022-01-01",
            "end_date": "2024-01-01",
            "is_current": True,
        },
    )
    assert exp.status_code == 201
    assert exp.json()["end_date"] is None

    # Certifications CRUD.
    cert = client.post(
        "/api/applicants/me/certifications/add",
        headers=ada,
        json={
            "name": "AWS SAA",
            "issuing_organization": "Amazon",
            "issue_date": "2023-05-01",
        },
    )
    assert cert.status_code == 201

    # Skills replace & delete.
    skills = client.put(
        "/api/applicants/me/skills/update",
        headers=ada,
        json={
            "skills": [
                {"name": "Python", "proficiency": "expert"},
                {"name": "FastAPI", "proficiency": "advanced"},
            ]
        },
    )
    assert skills.status_code == 200
    assert [s["skill"]["name"] for s in skills.json()] == ["fastapi", "python"]
    fastapi_skill_id = skills.json()[0]["skill"]["id"]

    full = client.get("/api/applicants/me/profile", headers=ada)
    assert full.status_code == 200
    assert len(full.json()["education"]) == 1
    assert len(full.json()["work_experiences"]) == 1
    assert len(full.json()["certifications"]) == 1
    assert len(full.json()["skills"]) == 2

    assert (
        client.delete(f"/api/applicants/me/skills/{fastapi_skill_id}/del", headers=ada).status_code
        == 200
    )
    assert len(client.get("/api/applicants/me/skills/list", headers=ada).json()) == 1
