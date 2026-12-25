from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from core.config import get_settings


@pytest.fixture()
def rate_limit_on(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_login_rate_limit_by_email_returns_429_and_isolates_users(
    client: TestClient,
    rate_limit_on: None,
) -> None:
    del rate_limit_on
    # 5 failed attempts for user1@example.com succeed (401), 6th is rate-limited (429).
    for _ in range(5):
        resp = client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": "wrong-password"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/auth/login",
        json={"email": "user1@example.com", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert "retry-after" in blocked.headers

    # A different email behind the same IP is NOT blocked by user1's email bucket.
    other = client.post(
        "/api/auth/login",
        json={"email": "user2@example.com", "password": "wrong-password"},
    )
    assert other.status_code == 401


def test_password_reset_request_rate_limit_by_ip(
    client: TestClient,
    rate_limit_on: None,
) -> None:
    del rate_limit_on
    for i in range(5):
        resp = client.post(
            "/api/auth/password-reset/request",
            json={"email": f"reset{i}@example.com"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert resp.status_code == 200

    blocked = client.post(
        "/api/auth/password-reset/request",
        json={"email": "reset5@example.com"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"


def test_prod_config_rejects_debug_and_wildcard_cors() -> None:
    from core.config import Settings

    with pytest.raises(ValueError, match="DEBUG must be false"):
        Settings(
            environment="prod",
            debug=True,
            jwt_secret_key="x" * 40,
            cloudinary_cloud_name="c",
            cloudinary_api_key="k",
            cloudinary_api_secret="s",
            brevo_api_key="b",
            brevo_sender_email="s@example.com",
            cors_origins=["https://seekr.app"],
        )

    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        Settings(
            environment="prod",
            debug=False,
            jwt_secret_key="x" * 40,
            cloudinary_cloud_name="c",
            cloudinary_api_key="k",
            cloudinary_api_secret="s",
            brevo_api_key="b",
            brevo_sender_email="s@example.com",
            cors_origins=["*"],
        )
