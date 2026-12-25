import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from audit.models import AuditLog
from audit.service import record_audit_log
from conftest import CapturingMailer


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
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["organisation"]["organisation_id"],
        data["user"]["id"],
    )


def test_audit_log_sanitizer_strips_secrets(test_db_session: Session) -> None:
    record_audit_log(
        test_db_session,
        action="test.sanitize",
        resource_type="user",
        details={
            "email": "safe@example.com",
            "password": "secret",
            "reset_otp": "123456",
            "refresh_token": "tok",
            "nested": {"api_key": "k", "cv_text": "untrusted", "ok": True},
        },
    )
    test_db_session.commit()
    row = test_db_session.scalar(select(AuditLog).where(AuditLog.action == "test.sanitize"))
    assert row is not None
    assert row.details == {"email": "safe@example.com", "nested": {"ok": True}}


def test_audit_logs_recorded_and_access_scoped(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    owner_a_headers, org_a_id, owner_a_id = _register_org(client, "ownera@audit.com", "Audit Org A")
    owner_b_headers, org_b_id, _ = _register_org(client, "ownerb@audit.com", "Audit Org B")

    # Promote Org A owner to platform admin in separate check later; create dedicated admin.
    admin_resp = client.post(
        "/api/auth/register/applicant",
        json={"email": "admin@audit.com", "password": "Password123!", "full_name": "Admin"},
    ).json()
    admin_user = test_db_session.get(User, uuid.UUID(admin_resp["user"]["id"]))
    assert admin_user is not None
    admin_user.is_platform_admin = True
    test_db_session.commit()
    admin_headers = {"Authorization": f"Bearer {admin_resp['tokens']['access_token']}"}

    # Invite recruiter to Org A.
    inv = client.post(
        f"/api/organisations/{org_a_id}/invitations/new-invite",
        headers=owner_a_headers,
        json={"email": "rec@audit.com", "role": "recruiter"},
    )
    assert inv.status_code == 201
    token = mailer.extract_last_token(to="rec@audit.com")
    rec_resp = client.post(
        "/api/auth/register/applicant",
        json={"email": "rec@audit.com", "password": "Password123!", "full_name": "Rec"},
    ).json()
    rec_headers = {"Authorization": f"Bearer {rec_resp['tokens']['access_token']}"}
    assert (
        client.post(
            "/api/organisations/invitations/accept", headers=rec_headers, json={"token": token}
        ).status_code
        == 200
    )

    # Admin verifies Org A -> Org A creates & publishes a job.
    assert (
        client.post(
            f"/api/admin/organisations/{org_a_id}/verify", headers=admin_headers
        ).status_code
        == 200
    )
    job = client.post(
        f"/api/organisations/{org_a_id}/jobs/new",
        headers=owner_a_headers,
        json={
            "title": "Audit Role",
            "description": "Role for testing audit trail entries.",
            "employment_type": "full_time",
        },
    ).json()
    assert (
        client.post(
            f"/api/organisations/{org_a_id}/jobs/{job['id']}/publish", headers=owner_a_headers
        ).status_code
        == 200
    )

    # Recruiter & other org blocked from Org A audit logs; non-admin blocked from admin endpoint.
    assert (
        client.get(f"/api/organisations/{org_a_id}/audit-logs/all", headers=rec_headers).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/organisations/{org_a_id}/audit-logs/all", headers=owner_b_headers
        ).status_code
        == 403
    )
    assert client.get("/api/admin/audit-logs/all", headers=owner_a_headers).status_code == 403

    # Org A owner sees only Org A events.
    org_a_logs = client.get(
        f"/api/organisations/{org_a_id}/audit-logs/all?page_size=50", headers=owner_a_headers
    )
    assert org_a_logs.status_code == 200
    actions = {item["action"] for item in org_a_logs.json()["items"]}
    assert {
        "auth.register",
        "invitation.created",
        "invitation.accepted",
        "admin.organisation_verified",
        "job.published",
    }.issubset(actions)
    assert all(item["organisation_id"] == org_a_id for item in org_a_logs.json()["items"])

    # Admin sees events across both organisations and can filter by action & user_id.
    admin_logs = client.get("/api/admin/audit-logs/all?page_size=100", headers=admin_headers)
    assert admin_logs.status_code == 200
    org_ids = {item["organisation_id"] for item in admin_logs.json()["items"]}
    assert org_a_id in org_ids and org_b_id in org_ids

    filtered = client.get(
        f"/api/admin/audit-logs/all?action=auth.register&user_id={owner_a_id}",
        headers=admin_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
