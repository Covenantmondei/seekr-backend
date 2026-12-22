from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import AuthToken, AuthTokenType, User
from conftest import CapturingMailer
from core.database import utcnow


def _register_applicant(
    client: TestClient,
    email: str = "ada@example.com",
    password: str = "Password123!",
    full_name: str = "Ada Lovelace",
) -> dict:
    response = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_register_applicant_and_duplicate_email_case_insensitive(
    client: TestClient,
    mailer: CapturingMailer,
) -> None:
    data = _register_applicant(client, email="  Ada@Example.COM  ")
    assert data["user"]["email"] == "ada@example.com"
    assert "is_email_verified" not in data["user"]
    assert data["organisation"] is None
    assert data["tokens"]["access_token"]
    assert data["tokens"]["refresh_token"]
    assert len(mailer.messages) == 0

    duplicate = client.post(
        "/api/auth/register/applicant",
        json={"email": "ada@example.com", "password": "Password123!", "full_name": "Ada Two"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_register_organisation_owner_creates_org_and_membership(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "owner@acme.example.com",
            "password": "Password123!",
            "full_name": "Grace Hopper",
            "organisation_name": "Acme Engineering",
            "organisation_industry": "Software",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["organisation"]["organisation_name"] == "Acme Engineering"
    assert data["organisation"]["organisation_status"] == "pending"
    assert data["organisation"]["is_personal"] is False
    assert data["organisation"]["role"] == "owner"


def test_register_independent_recruiter_creates_personal_org(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/auth/register/recruiter",
        json={
            "email": "recruiter@example.com",
            "password": "Password123!",
            "full_name": "Alan Turing",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["organisation"]["organisation_name"] == "Alan Turing"
    assert data["organisation"]["is_personal"] is True
    assert data["organisation"]["role"] == "owner"


def test_login_success_wrong_password_and_inactive(
    client: TestClient,
    test_db_session: Session,
) -> None:
    _register_applicant(client)

    ok = client.post(
        "/api/auth/login",
        json={"email": "ADA@example.com", "password": "Password123!"},
    )
    assert ok.status_code == 200
    assert ok.json()["tokens"]["access_token"]

    bad = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "WrongPassword1!"},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

    user = test_db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    user.is_active = False
    test_db_session.commit()

    inactive = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "Password123!"},
    )
    assert inactive.status_code == 401
    assert inactive.json()["error"]["code"] == "ACCOUNT_INACTIVE"


def test_refresh_rotation_and_reuse_detection(client: TestClient) -> None:
    data = _register_applicant(client)
    first_refresh = data["tokens"]["refresh_token"]

    rotated = client.post("/api/auth/refresh", json={"refresh_token": first_refresh})
    assert rotated.status_code == 200
    second_refresh = rotated.json()["refresh_token"]
    assert second_refresh != first_refresh

    # Reusing the old refresh token should fail AND revoke the newly issued session.
    reused = client.post("/api/auth/refresh", json={"refresh_token": first_refresh})
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

    after_reuse = client.post("/api/auth/refresh", json={"refresh_token": second_refresh})
    assert after_reuse.status_code == 401


def test_logout_and_logout_all(client: TestClient) -> None:
    reg = _register_applicant(client)
    access_token = reg["tokens"]["access_token"]
    refresh_1 = reg["tokens"]["refresh_token"]

    login_2 = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "Password123!"},
    )
    refresh_2 = login_2.json()["tokens"]["refresh_token"]

    out = client.post("/api/auth/logout", json={"refresh_token": refresh_1})
    assert out.status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": refresh_1}).status_code == 401

    out_all = client.post(
        "/api/auth/logout-all",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert out_all.status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": refresh_2}).status_code == 401


def test_password_reset_otp_flow_and_no_enumeration(
    client: TestClient,
    mailer: CapturingMailer,
    test_db_session: Session,
) -> None:
    reg = _register_applicant(client)
    old_refresh = reg["tokens"]["refresh_token"]
    _register_applicant(client, email="bob@example.com", full_name="Bob Smith")

    unknown = client.post(
        "/api/auth/password-reset/request",
        json={"email": "nobody@example.com"},
    )
    assert unknown.status_code == 200
    assert len(mailer.messages) == 0

    req = client.post(
        "/api/auth/password-reset/request",
        json={"email": "ada@example.com"},
    )
    assert req.status_code == 200
    assert req.json()["message"] == unknown.json()["message"]
    otp = mailer.extract_last_otp(to="ada@example.com")
    assert len(otp) == 6 and otp.isdigit()
    assert "http" not in mailer.messages[-1].body

    # Wrong OTP fails
    wrong_otp = "000000" if otp != "000000" else "999999"
    bad = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "ada@example.com", "otp": wrong_otp, "new_password": "NewPassword456!"},
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_RESET_OTP"

    # Valid OTP bound to wrong email fails
    cross_user = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "bob@example.com", "otp": otp, "new_password": "NewPassword456!"},
    )
    assert cross_user.status_code == 400
    assert cross_user.json()["error"]["code"] == "INVALID_RESET_OTP"

    # Resend invalidates previous OTP
    resend = client.post("/api/auth/password-reset/request", json={"email": "ada@example.com"})
    assert resend.status_code == 200
    new_otp = mailer.extract_last_otp(to="ada@example.com")
    if new_otp != otp:
        old_attempt = client.post(
            "/api/auth/password-reset/confirm",
            json={"email": "ada@example.com", "otp": otp, "new_password": "NewPassword456!"},
        )
        assert old_attempt.status_code == 400

    # Valid OTP resets password
    confirm = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "ADA@example.com", "otp": new_otp, "new_password": "NewPassword456!"},
    )
    assert confirm.status_code == 200

    # Old refresh token revoked and old password fails.
    assert client.post("/api/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "ada@example.com", "password": "Password123!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "ada@example.com", "password": "NewPassword456!"},
        ).status_code
        == 200
    )

    # Reset OTP cannot be reused.
    reused = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "ada@example.com", "otp": new_otp, "new_password": "AnotherPassword789!"},
    )
    assert reused.status_code == 400

    # Expired OTP check
    bob_req = client.post("/api/auth/password-reset/request", json={"email": "bob@example.com"})
    assert bob_req.status_code == 200
    bob_otp = mailer.extract_last_otp(to="bob@example.com")
    bob = test_db_session.scalar(select(User).where(User.email == "bob@example.com"))
    assert bob is not None
    record = test_db_session.scalar(
        select(AuthToken).where(
            AuthToken.user_id == bob.id,
            AuthToken.token_type == AuthTokenType.PASSWORD_RESET,
            AuthToken.used_at.is_(None),
            AuthToken.revoked_at.is_(None),
        )
    )
    assert record is not None
    record.expires_at = utcnow() - timedelta(minutes=1)
    test_db_session.commit()

    expired = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "bob@example.com", "otp": bob_otp, "new_password": "NewPassword456!"},
    )
    assert expired.status_code == 400
    assert expired.json()["error"]["code"] == "OTP_EXPIRED"


def test_password_reset_otp_max_attempts_lockout(
    client: TestClient,
    mailer: CapturingMailer,
) -> None:
    _register_applicant(client, email="cara@example.com", full_name="Cara Dev")
    client.post("/api/auth/password-reset/request", json={"email": "cara@example.com"})
    real_otp = mailer.extract_last_otp(to="cara@example.com")
    wrong_otp = "111111" if real_otp != "111111" else "222222"

    for attempt in range(4):
        resp = client.post(
            "/api/auth/password-reset/confirm",
            json={
                "email": "cara@example.com",
                "otp": wrong_otp,
                "new_password": "NewPassword456!",
            },
        )
        assert resp.status_code == 400, f"Attempt {attempt + 1} failed unexpectedly"
        assert resp.json()["error"]["code"] == "INVALID_RESET_OTP"

    fifth = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "cara@example.com", "otp": wrong_otp, "new_password": "NewPassword456!"},
    )
    assert fifth.status_code == 400
    assert fifth.json()["error"]["code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"

    # Even the real OTP is now revoked
    after_lockout = client.post(
        "/api/auth/password-reset/confirm",
        json={"email": "cara@example.com", "otp": real_otp, "new_password": "NewPassword456!"},
    )
    assert after_lockout.status_code == 400
    assert after_lockout.json()["error"]["code"] == "INVALID_RESET_OTP"
