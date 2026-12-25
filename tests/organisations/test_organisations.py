from fastapi.testclient import TestClient


def _register_org(
    client: TestClient,
    email: str = "owner@acme.example.com",
    org_name: str = "Acme Corp",
) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": "Org Owner",
            "organisation_name": org_name,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["organisation"]["organisation_id"],
    )


def test_create_list_get_and_update_organisation(client: TestClient) -> None:
    headers, first_org_id = _register_org(client, org_name="Acme Corp")

    created = client.post(
        "/api/organisations/new",
        headers=headers,
        json={
            "name": "Acme Corp",
            "description": "Second branch",
            "industry": "Technology",
            "location": "Berlin",
        },
    )
    assert created.status_code == 201, created.text
    second_org = created.json()
    assert second_org["id"] != first_org_id
    assert second_org["slug"].startswith("acme-corp-")
    assert second_org["role"] == "owner"
    assert second_org["status"] == "pending"
    assert second_org["is_personal"] is False

    listed = client.get("/api/organisations/all", headers=headers)
    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()} == {first_org_id, second_org["id"]}

    fetched = client.get(f"/api/organisations/{second_org['id']}/details", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["location"] == "Berlin"

    updated = client.patch(
        f"/api/organisations/{second_org['id']}/update",
        headers=headers,
        json={"name": "Acme Labs", "location": "Remote"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Acme Labs"
    assert updated.json()["location"] == "Remote"
    # Slug remains stable after rename.
    assert updated.json()["slug"] == second_org["slug"]
