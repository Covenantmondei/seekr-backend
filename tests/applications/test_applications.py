import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from applications import service as app_service
from conftest import CapturingMailer
from organisations.models import Organisation, OrganisationStatus

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def _create_verified_org_with_job(
    client: TestClient,
    db: Session,
    email: str,
    org_name: str,
    *,
    ai_screening_enabled: bool = True,
) -> tuple[dict[str, str], str, str]:
    reg = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": f"{org_name} Owner",
            "organisation_name": org_name,
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['tokens']['access_token']}"}
    org_id = reg["organisation"]["organisation_id"]
    org = db.get(Organisation, uuid.UUID(org_id))
    assert org is not None
    org.status = OrganisationStatus.VERIFIED
    db.commit()

    job = client.post(
        f"/api/organisations/{org_id}/jobs/new",
        headers=headers,
        json={
            "title": f"{org_name} Backend Engineer",
            "description": "Build and scale backend services using FastAPI.",
            "employment_type": "full_time",
            "ai_screening_enabled": ai_screening_enabled,
        },
    ).json()
    pub = client.post(f"/api/organisations/{org_id}/jobs/{job['id']}/publish", headers=headers)
    assert pub.status_code == 200
    return headers, org_id, job["id"]


def _register_applicant_with_cv(
    client: TestClient,
    email: str,
    full_name: str,
) -> tuple[dict[str, str], str]:
    reg = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": full_name},
    ).json()
    headers = {"Authorization": f"Bearer {reg['tokens']['access_token']}"}
    cv = client.post(
        "/api/applicants/me/resumes/upload",
        headers=headers,
        data={"title": f"{full_name} CV"},
        files={"file": ("cv.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert cv.status_code == 201
    return headers, cv.json()["id"]


def test_apply_consent_duplicate_soft_deleted_cv_and_recruiter_flow(
    client: TestClient,
    test_db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued_eval_ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        app_service,
        "enqueue_evaluation",
        lambda _db, eval_id: queued_eval_ids.append(eval_id),
    )
    org_a_headers, org_a_id, job_ai_id = _create_verified_org_with_job(
        client, test_db_session, "ownera@acme.com", "Acme", ai_screening_enabled=True
    )
    _, _, job_no_ai_id = _create_verified_org_with_job(
        client, test_db_session, "ownerc@gamma.com", "Gamma", ai_screening_enabled=False
    )
    org_b_headers, org_b_id, _ = _create_verified_org_with_job(
        client, test_db_session, "ownerb@beta.com", "Beta", ai_screening_enabled=True
    )

    ada_headers, ada_cv_id = _register_applicant_with_cv(client, "ada@example.com", "Ada Lovelace")
    bob_headers, bob_cv_id = _register_applicant_with_cv(client, "bob@example.com", "Bob Smith")

    # Cannot apply with someone else's CV.
    foreign_cv = client.post(
        f"/api/jobs/{job_ai_id}/applications/apply",
        headers=ada_headers,
        json={"resume_id": bob_cv_id, "ai_consent": True},
    )
    assert foreign_cv.status_code == 404

    # AI enabled + consent=True -> screening_pending.
    app_ai = client.post(
        f"/api/jobs/{job_ai_id}/applications/apply",
        headers=ada_headers,
        json={"resume_id": ada_cv_id, "cover_letter": "Hire me!", "ai_consent": True},
    )
    assert app_ai.status_code == 201, app_ai.text
    app_id = app_ai.json()["id"]
    assert app_ai.json()["status"] == "screening_pending"
    assert app_ai.json()["ai_consent"] is True
    assert app_ai.json()["ai_consent_at"] is not None
    assert [h["to_status"] for h in app_ai.json()["stage_history"]] == [
        "submitted",
        "screening_pending",
    ]
    assert len(queued_eval_ids) == 1

    # Duplicate application blocked.
    dup = client.post(
        f"/api/jobs/{job_ai_id}/applications/apply",
        headers=ada_headers,
        json={"resume_id": ada_cv_id, "ai_consent": True},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "ALREADY_APPLIED"

    # AI enabled + consent=False -> awaiting_recruiter_review.
    bob_app = client.post(
        f"/api/jobs/{job_ai_id}/applications/apply",
        headers=bob_headers,
        json={"resume_id": bob_cv_id, "ai_consent": False},
    )
    assert bob_app.status_code == 201
    assert bob_app.json()["status"] == "awaiting_recruiter_review"
    bob_app_id = bob_app.json()["id"]

    # AI disabled + consent=True -> awaiting_recruiter_review.
    no_ai_app = client.post(
        f"/api/jobs/{job_no_ai_id}/applications/apply",
        headers=ada_headers,
        json={"resume_id": ada_cv_id, "ai_consent": True},
    )
    assert no_ai_app.status_code == 201
    assert no_ai_app.json()["status"] == "awaiting_recruiter_review"

    # Soft-deleting CV keeps it downloadable in already-submitted application,
    # but blocks new applications using it.
    assert (
        client.delete(
            f"/api/applicants/me/resumes/{ada_cv_id}/del", headers=ada_headers
        ).status_code
        == 200
    )
    cv_dl = client.get(
        f"/api/organisations/{org_a_id}/applications/{app_id}/resume",
        headers=org_a_headers,
    )
    assert cv_dl.status_code == 200
    assert cv_dl.content == SAMPLE_PDF

    # Org B cannot view or download Org A's application.
    assert (
        client.get(
            f"/api/organisations/{org_b_id}/applications/{app_id}/detail",
            headers=org_b_headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/organisations/{org_b_id}/applications/{app_id}/resume",
            headers=org_b_headers,
        ).status_code
        == 404
    )

    # Recruiter search & filters.
    assert (
        client.get(
            f"/api/organisations/{org_a_id}/applications/all?q=Ada", headers=org_a_headers
        ).json()["total"]
        == 1
    )
    assert (
        client.get(
            f"/api/organisations/{org_a_id}/applications/all?ai_consent=false",
            headers=org_a_headers,
        ).json()["total"]
        == 1
    )
    assert (
        client.get(
            f"/api/organisations/{org_a_id}/jobs/{job_ai_id}/applications/all?status=screening_pending",
            headers=org_a_headers,
        ).json()["total"]
        == 1
    )

    # Recruiter detail includes applicant profile, soft-deleted flag on CV, and history.
    detail = client.get(
        f"/api/organisations/{org_a_id}/applications/{app_id}/detail",
        headers=org_a_headers,
    )
    assert detail.status_code == 200
    assert detail.json()["applicant"]["email"] == "ada@example.com"
    assert detail.json()["resume"]["is_deleted"] is True

    # Recruiter cannot set withdrawn directly.
    assert (
        client.patch(
            f"/api/organisations/{org_a_id}/applications/{app_id}/status",
            headers=org_a_headers,
            json={"status": "withdrawn"},
        ).status_code
        == 400
    )

    # Shortlist -> interview_pending -> invalid jump rejected -> reject finalized.
    shortlisted = client.post(
        f"/api/organisations/{org_a_id}/applications/{app_id}/shortlist",
        headers=org_a_headers,
        json={"reason": "Great match"},
    )
    assert shortlisted.status_code == 200
    assert shortlisted.json()["status"] == "shortlisted"

    rejected = client.post(
        f"/api/organisations/{org_a_id}/applications/{app_id}/reject",
        headers=org_a_headers,
        json={"reason": "Role filled"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    # Applicant cannot withdraw after final decision.
    late_withdraw = client.post(
        f"/api/applicants/me/applications/{app_id}/withdraw",
        headers=ada_headers,
    )
    assert late_withdraw.status_code == 400
    assert late_withdraw.json()["error"]["code"] == "APPLICATION_FINALIZED"

    # Bob can withdraw before final decision.
    withdrawn = client.post(
        f"/api/applicants/me/applications/{bob_app_id}/withdraw",
        headers=bob_headers,
        json={"reason": "Accepted another offer"},
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "withdrawn"
    assert withdrawn.json()["withdrawn_at"] is not None

    # Recruiter cannot shortlist a withdrawn application.
    after_withdraw = client.post(
        f"/api/organisations/{org_a_id}/applications/{bob_app_id}/shortlist",
        headers=org_a_headers,
    )
    assert after_withdraw.status_code == 400
    assert after_withdraw.json()["error"]["code"] == "APPLICATION_FINALIZED"


def test_interviewer_can_read_but_cannot_shortlist_or_reject(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    owner_headers, org_id, job_id = _create_verified_org_with_job(
        client, test_db_session, "owner@intorg.com", "IntOrg"
    )
    ada_headers, ada_cv_id = _register_applicant_with_cv(client, "ada2@example.com", "Ada Two")
    app_id = client.post(
        f"/api/jobs/{job_id}/applications/apply",
        headers=ada_headers,
        json={"resume_id": ada_cv_id, "ai_consent": False},
    ).json()["id"]

    client.post(
        f"/api/organisations/{org_id}/invitations/new-invite",
        headers=owner_headers,
        json={"email": "int@intorg.com", "role": "interviewer"},
    )
    token = mailer.extract_last_token(to="int@intorg.com")
    int_headers = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/register/applicant",
                json={"email": "int@intorg.com", "password": "Password123!", "full_name": "Int"},
            ).json()["tokens"]["access_token"]
        )
    }
    client.post(
        "/api/organisations/invitations/accept",
        headers=int_headers,
        json={"token": token},
    )

    assert (
        client.get(
            f"/api/organisations/{org_id}/applications/{app_id}/detail",
            headers=int_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/organisations/{org_id}/applications/{app_id}/resume",
            headers=int_headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/organisations/{org_id}/applications/{app_id}/shortlist",
            headers=int_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/organisations/{org_id}/applications/{app_id}/reject",
            headers=int_headers,
        ).status_code
        == 403
    )
