import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from conftest import CapturingMailer
from organisations.models import Organisation, OrganisationStatus


def test_cross_tenant_and_role_regression_matrix(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    # Set up Org A (verified) with owner + interviewer, Org B (verified), and an applicant.
    org_a_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "ownera@sec.com",
            "password": "Password123!",
            "full_name": "Owner A",
            "organisation_name": "Sec Org A",
        },
    ).json()
    owner_a_headers = {"Authorization": f"Bearer {org_a_resp['tokens']['access_token']}"}
    org_a_id = org_a_resp["organisation"]["organisation_id"]

    org_b_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "ownerb@sec.com",
            "password": "Password123!",
            "full_name": "Owner B",
            "organisation_name": "Sec Org B",
        },
    ).json()
    owner_b_headers = {"Authorization": f"Bearer {org_b_resp['tokens']['access_token']}"}
    org_b_id = org_b_resp["organisation"]["organisation_id"]

    for oid in (org_a_id, org_b_id):
        org = test_db_session.get(Organisation, uuid.UUID(oid))
        assert org is not None
        org.status = OrganisationStatus.VERIFIED
    test_db_session.commit()

    # Invite interviewer to Org A.
    inv = client.post(
        f"/api/organisations/{org_a_id}/invitations/new-invite",
        headers=owner_a_headers,
        json={"email": "int@sec.com", "role": "interviewer"},
    )
    assert inv.status_code == 201
    token = mailer.extract_last_token(to="int@sec.com")
    int_resp = client.post(
        "/api/auth/register/applicant",
        json={"email": "int@sec.com", "password": "Password123!", "full_name": "Interviewer"},
    ).json()
    int_headers = {"Authorization": f"Bearer {int_resp['tokens']['access_token']}"}
    assert (
        client.post(
            "/api/organisations/invitations/accept", headers=int_headers, json={"token": token}
        ).status_code
        == 200
    )

    # Applicant (non-member, non-admin).
    app_resp = client.post(
        "/api/auth/register/applicant",
        json={"email": "candidate@sec.com", "password": "Password123!", "full_name": "Candidate"},
    ).json()
    app_headers = {"Authorization": f"Bearer {app_resp['tokens']['access_token']}"}

    # Unauthenticated calls rejected with 401.
    for path in (
        "/api/admin/organisations/all",
        "/api/admin/audit-logs/all",
        "/api/notifications/all",
        f"/api/organisations/{org_a_id}/reports/overview",
        f"/api/organisations/{org_a_id}/audit-logs/all",
    ):
        assert client.get(path).status_code == 401, path

    # Non-admins cannot hit platform admin endpoints.
    for headers in (owner_a_headers, int_headers, app_headers):
        assert client.get("/api/admin/organisations/all", headers=headers).status_code == 403
        assert client.get("/api/admin/audit-logs/all", headers=headers).status_code == 403
        assert (
            client.post(f"/api/admin/organisations/{org_b_id}/verify", headers=headers).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/admin/organisations/{org_b_id}/suspend",
                headers=headers,
                json={"reason": "Unauthorized attempt"},
            ).status_code
            == 403
        )

    # Interviewer cannot access reporting, audit logs, or write org resources.
    assert (
        client.get(
            f"/api/organisations/{org_a_id}/reports/overview", headers=int_headers
        ).status_code
        == 403
    )
    assert (
        client.get(f"/api/organisations/{org_a_id}/audit-logs/all", headers=int_headers).status_code
        == 403
    )

    # Org B owner cannot read Org A's reports, audit logs, interviews, or applications.
    for path in (
        f"/api/organisations/{org_a_id}/reports/overview",
        f"/api/organisations/{org_a_id}/audit-logs/all",
        f"/api/organisations/{org_a_id}/interviews/all",
        f"/api/organisations/{org_a_id}/applications/all",
    ):
        assert client.get(path, headers=owner_b_headers).status_code == 403, path

    # Applicant cannot read any org endpoint.
    for path in (
        f"/api/organisations/{org_a_id}/details",
        f"/api/organisations/{org_a_id}/reports/overview",
        f"/api/organisations/{org_a_id}/audit-logs/all",
        f"/api/organisations/{org_a_id}/applications/all",
    ):
        assert client.get(path, headers=app_headers).status_code == 403, path
