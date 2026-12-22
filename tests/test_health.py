from fastapi.testclient import TestClient


def test_health_check(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert "X-Request-ID" in response.headers


def test_openapi_has_no_v1_prefix(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]
    assert "/api/health" in paths
    assert "/api/auth/login" in paths
    assert "/api/users/me" in paths
    assert all("/v1/" not in path for path in paths)


def test_openapi_exposes_jwt_and_permission_auth_schemes(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    schemes = spec["components"]["securitySchemes"]
    assert schemes["HttpJwtAuth"]["type"] == "http"
    assert schemes["HttpJwtAuth"]["scheme"] == "bearer"
    assert schemes["PermissionAuth"]["type"] == "http"
    assert schemes["PermissionAuth"]["scheme"] == "bearer"
    assert "HTTPBearer" not in schemes
    assert spec["paths"]["/api/users/me"]["get"]["security"] == [{"HttpJwtAuth": []}]
