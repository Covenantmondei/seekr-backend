from fastapi.testclient import TestClient


def test_users_me_requires_auth(client: TestClient) -> None:
    response = client.get("/api/users/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_get_update_me_and_change_password(client: TestClient) -> None:
    reg = client.post(
        "/api/auth/register/applicant",
        json={
            "email": "ada@example.com",
            "password": "Password123!",
            "full_name": "Ada Lovelace",
        },
    ).json()
    headers = {"Authorization": f"Bearer {reg['tokens']['access_token']}"}
    old_refresh = reg["tokens"]["refresh_token"]

    me = client.get("/api/users/me", headers=headers)
    assert me.status_code == 200
    body = me.json()
    assert body["has_applicant_profile"] is True
    assert body["applicant_profile_id"] is not None
    assert body["organisations"] == []

    updated = client.patch(
        "/api/users/me",
        headers=headers,
        json={"full_name": "Ada Byron", "phone": "+447700900999"},
    )
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Ada Byron"
    assert updated.json()["phone"] == "+447700900999"

    wrong_pw = client.post(
        "/api/users/me/change-password",
        headers=headers,
        json={"current_password": "WrongPassword1!", "new_password": "NewPassword456!"},
    )
    assert wrong_pw.status_code == 400
    assert wrong_pw.json()["error"]["code"] == "INVALID_PASSWORD"

    changed = client.post(
        "/api/users/me/change-password",
        headers=headers,
        json={"current_password": "Password123!", "new_password": "NewPassword456!"},
    )
    assert changed.status_code == 200
    assert changed.json()["refresh_token"] != old_refresh
    assert client.post("/api/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401
