from fastapi.testclient import TestClient

from conftest import CapturingMailer


def _register_org(client: TestClient, email: str, org_name: str) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": f"{org_name} Owner",
            "organisation_name": org_name,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["organisation"]["organisation_id"],
    )


def test_cross_tenant_isolation(client: TestClient, mailer: CapturingMailer) -> None:
    a_headers, org_a = _register_org(client, "owner@orga.com", "Org A")
    b_headers, org_b = _register_org(client, "owner@orgb.com", "Org B")

    org_b_member_id = client.get(
        f"/api/organisations/{org_b}/members/all", headers=b_headers
    ).json()[0]["id"]
    org_b_inv_id = client.post(
        f"/api/organisations/{org_b}/invitations/new-invite",
        headers=b_headers,
        json={"email": "invitee@orgb.com", "role": "recruiter"},
    ).json()["id"]
    org_b_job_id = client.post(
        f"/api/organisations/{org_b}/jobs/new",
        headers=b_headers,
        json={
            "title": "Org B Secret Role",
            "description": "Internal role description for Org B only.",
            "employment_type": "full_time",
        },
    ).json()["id"]

    # Org A owner cannot access Org B endpoints at all (403 ORG_ACCESS_DENIED).
    assert client.get(f"/api/organisations/{org_b}/details", headers=a_headers).status_code == 403
    assert (
        client.patch(
            f"/api/organisations/{org_b}/update", headers=a_headers, json={"name": "Hacked"}
        ).status_code
        == 403
    )
    assert (
        client.get(f"/api/organisations/{org_b}/members/all", headers=a_headers).status_code == 403
    )
    assert (
        client.get(
            f"/api/organisations/{org_b}/invitations/all-invites", headers=a_headers
        ).status_code
        == 403
    )
    assert client.get(f"/api/organisations/{org_b}/jobs/all", headers=a_headers).status_code == 403

    # Using Org B resource IDs inside Org A's URL returns 404 (no cross-tenant leakage).
    assert (
        client.patch(
            f"/api/organisations/{org_a}/members/{org_b_member_id}/update",
            headers=a_headers,
            json={"role": "interviewer"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/organisations/{org_a}/invitations/{org_b_inv_id}/del",
            headers=a_headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/organisations/{org_a}/jobs/{org_b_job_id}/detail", headers=a_headers
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/organisations/{org_a}/jobs/{org_b_job_id}/update",
            headers=a_headers,
            json={"title": "Tampered Title"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/organisations/{org_a}/jobs/{org_b_job_id}",
            headers=a_headers,
        ).status_code
        == 404
    )
    assert len(mailer.messages) == 1
