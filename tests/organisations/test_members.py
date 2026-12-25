from fastapi.testclient import TestClient

from conftest import CapturingMailer


def _register_user(client: TestClient, email: str, full_name: str = "Team User") -> dict[str, str]:
    resp = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": full_name},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def _register_org(client: TestClient, email: str, org_name: str) -> tuple[dict[str, str], str]:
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


def _invite_and_accept(
    client: TestClient,
    mailer: CapturingMailer,
    owner_headers: dict[str, str],
    org_id: str,
    member_email: str,
    member_headers: dict[str, str],
    role: str = "recruiter",
) -> str:
    inv = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": member_email, "role": role},
    )
    assert inv.status_code == 201, inv.text
    token = mailer.extract_last_token(to=member_email)
    accepted = client.post(
        "/api/organisations/invitations/accept",
        headers=member_headers,
        json={"token": token},
    )
    assert accepted.status_code == 200, accepted.text
    return accepted.json()["id"]


def test_member_list_role_change_owner_guards_and_removal(
    client: TestClient,
    mailer: CapturingMailer,
) -> None:
    owner_headers, org_id = _register_org(client, "owner@acme.com", "Acme")
    admin_headers = _register_user(client, "admin@acme.com", "Alice Admin")
    rec_headers = _register_user(client, "rec@acme.com", "Bob Recruiter")

    admin_member_id = _invite_and_accept(
        client, mailer, owner_headers, org_id, "admin@acme.com", admin_headers, role="admin"
    )
    rec_member_id = _invite_and_accept(
        client, mailer, owner_headers, org_id, "rec@acme.com", rec_headers, role="recruiter"
    )

    members = client.get(f"/api/organisations/{org_id}/members/all", headers=rec_headers)
    assert members.status_code == 200
    assert len(members.json()) == 3
    owner_member_id = next(m["id"] for m in members.json() if m["role"] == "owner")

    # Last owner cannot be demoted or removed.
    assert (
        client.patch(
            f"/api/organisations/{org_id}/members/{owner_member_id}/update",
            headers=owner_headers,
            json={"role": "admin"},
        ).status_code
        == 400
    )
    assert (
        client.delete(
            f"/api/organisations/{org_id}/members/{owner_member_id}/remove",
            headers=owner_headers,
        ).status_code
        == 400
    )

    # Admin cannot modify or remove an owner or promote someone to owner.
    assert (
        client.patch(
            f"/api/organisations/{org_id}/members/{owner_member_id}/update",
            headers=admin_headers,
            json={"role": "recruiter"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/organisations/{org_id}/members/{rec_member_id}/update",
            headers=admin_headers,
            json={"role": "owner"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/organisations/{org_id}/members/{owner_member_id}/remove",
            headers=admin_headers,
        ).status_code
        == 403
    )

    # Admin can demote recruiter to interviewer.
    updated = client.patch(
        f"/api/organisations/{org_id}/members/{rec_member_id}/update",
        headers=admin_headers,
        json={"role": "interviewer"},
    )
    assert updated.status_code == 200
    assert updated.json()["role"] == "interviewer"

    # Recruiter can leave themselves.
    leave = client.delete(
        f"/api/organisations/{org_id}/members/{rec_member_id}/remove",
        headers=rec_headers,
    )
    assert leave.status_code == 200
    assert (
        client.get(f"/api/organisations/{org_id}/details", headers=rec_headers).status_code == 403
    )

    # Re-inviting a removed member reactivates them cleanly.
    reactivated_id = _invite_and_accept(
        client, mailer, owner_headers, org_id, "rec@acme.com", rec_headers, role="recruiter"
    )
    assert reactivated_id == rec_member_id

    # Owner can remove admin.
    removed = client.delete(
        f"/api/organisations/{org_id}/members/{admin_member_id}/remove",
        headers=owner_headers,
    )
    assert removed.status_code == 200
    assert (
        client.get(f"/api/organisations/{org_id}/details", headers=admin_headers).status_code == 403
    )
