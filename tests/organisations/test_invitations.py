import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from conftest import CapturingMailer
from core.database import utcnow
from organisations.models import OrganisationInvitation


def test_invitation_lifecycle_and_guards(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    owner_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "owner@acme.com",
            "password": "Password123!",
            "full_name": "Org Owner",
            "organisation_name": "Acme",
        },
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_resp['tokens']['access_token']}"}
    org_id = owner_resp["organisation"]["organisation_id"]

    # Personal org cannot invite members.
    rec_resp = client.post(
        "/api/auth/register/recruiter",
        json={
            "email": "solo@example.com",
            "password": "Password123!",
            "full_name": "Solo Recruiter",
        },
    ).json()
    solo_headers = {"Authorization": f"Bearer {rec_resp['tokens']['access_token']}"}
    solo_org_id = rec_resp["organisation"]["organisation_id"]
    personal_inv = client.post(
        f"/api/organisations/{solo_org_id}/invitations/new-invite",
        headers=solo_headers,
        json={"email": "other@example.com", "role": "recruiter"},
    )
    assert personal_inv.status_code == 400
    assert personal_inv.json()["error"]["code"] == "PERSONAL_ORG_NO_INVITES"

    # Cannot invite existing active member.
    already = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "owner@acme.com", "role": "admin"},
    )
    assert already.status_code == 409

    # Create invitation and duplicate replaces old pending invite.
    inv1 = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "new@acme.com", "role": "recruiter"},
    )
    assert inv1.status_code == 201
    token1 = mailer.extract_last_token(to="new@acme.com")

    inv2 = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "new@acme.com", "role": "interviewer"},
    )
    assert inv2.status_code == 201
    token2 = mailer.extract_last_token(to="new@acme.com")
    assert token1 != token2

    # Register wrong user & right user.
    wrong_headers = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/register/applicant",
                json={"email": "wrong@acme.com", "password": "Password123!", "full_name": "Wrong"},
            ).json()["tokens"]["access_token"]
        )
    }
    right_headers = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/register/applicant",
                json={"email": "new@acme.com", "password": "Password123!", "full_name": "New Hire"},
            ).json()["tokens"]["access_token"]
        )
    }

    # Revoked first token fails.
    assert (
        client.post(
            "/api/organisations/invitations/accept",
            headers=right_headers,
            json={"token": token1},
        ).status_code
        == 400
    )

    # Wrong email cannot accept invite.
    mismatch = client.post(
        "/api/organisations/invitations/accept",
        headers=wrong_headers,
        json={"token": token2},
    )
    assert mismatch.status_code == 403
    assert mismatch.json()["error"]["code"] == "INVITATION_EMAIL_MISMATCH"

    # Right email accepts invite.
    accepted = client.post(
        "/api/organisations/invitations/accept",
        headers=right_headers,
        json={"token": token2},
    )
    assert accepted.status_code == 200
    assert accepted.json()["role"] == "interviewer"

    # Revoke & expiry checks.
    inv3 = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "revoke@acme.com", "role": "recruiter"},
    )
    revoked = client.delete(
        f"/api/organisations/{org_id}/invitations/{inv3.json()['id']}/del",
        headers=owner_headers,
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"

    inv4 = client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "expired@acme.com", "role": "recruiter"},
    )
    expired_token = mailer.extract_last_token(to="expired@acme.com")
    record = test_db_session.scalar(
        select(OrganisationInvitation).where(
            OrganisationInvitation.id == uuid.UUID(inv4.json()["id"])
        )
    )
    assert record is not None
    record.expires_at = utcnow() - timedelta(minutes=5)
    test_db_session.commit()

    exp_headers = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/register/applicant",
                json={
                    "email": "expired@acme.com",
                    "password": "Password123!",
                    "full_name": "Late User",
                },
            ).json()["tokens"]["access_token"]
        )
    }
    expired_resp = client.post(
        "/api/organisations/invitations/accept",
        headers=exp_headers,
        json={"token": expired_token},
    )
    assert expired_resp.status_code == 400
    assert expired_resp.json()["error"]["code"] == "INVITATION_EXPIRED"
