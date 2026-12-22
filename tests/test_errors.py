from fastapi.testclient import TestClient


def test_not_found_uses_consistent_error_format(client: TestClient) -> None:
    response = client.get("/api/does-not-exist", headers={"X-Request-ID": "req-test-404"})
    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "req-test-404"
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["request_id"] == "req-test-404"
    assert "message" in body["error"]


def test_validation_error_uses_consistent_error_format(client: TestClient) -> None:
    response = client.post(
        "/api/auth/register/applicant",
        json={"email": "not-an-email", "password": "short", "full_name": "A"},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)
    fields = {item["field"] for item in body["error"]["details"]}
    assert {"email", "password", "full_name"} <= fields
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
