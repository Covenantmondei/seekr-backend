from fastapi.testclient import TestClient

from conftest import InMemoryFileStorage
from core.config import get_settings

SAMPLE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
SAMPLE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
SAMPLE_WEBP = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24


def _register_org(client: TestClient, email: str, org_name: str) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": email,
            "password": "Password123!",
            "full_name": "Owner",
            "organisation_name": org_name,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['tokens']['access_token']}"},
        data["organisation"]["organisation_id"],
    )


def test_organisation_logo_upload_replace_delete_and_access_control(
    client: TestClient,
    storage: InMemoryFileStorage,
) -> None:
    a_headers, org_a = _register_org(client, "ownera@logo.com", "Logo Org A")
    b_headers, _ = _register_org(client, "ownerb@logo.com", "Logo Org B")

    # Cross-org upload blocked.
    assert (
        client.post(
            f"/api/organisations/{org_a}/logo/upload",
            headers=b_headers,
            files={"file": ("logo.png", SAMPLE_PNG, "image/png")},
        ).status_code
        == 403
    )

    # Invalid & oversized rejected.
    assert (
        client.post(
            f"/api/organisations/{org_a}/logo/upload",
            headers=a_headers,
            files={"file": ("fake.png", b"not-an-image", "image/png")},
        ).status_code
        == 400
    )
    too_big = SAMPLE_PNG + b"0" * (get_settings().max_logo_size_bytes + 1)
    assert (
        client.post(
            f"/api/organisations/{org_a}/logo/upload",
            headers=a_headers,
            files={"file": ("big.png", too_big, "image/png")},
        ).status_code
        == 413
    )

    # Upload PNG logo.
    first = client.post(
        f"/api/organisations/{org_a}/logo/upload",
        headers=a_headers,
        files={"file": ("logo.png", SAMPLE_PNG, "image/png")},
    )
    assert first.status_code == 200
    first_url = first.json()["logo_url"]
    assert first_url.startswith("https://res.cloudinary.com/")
    assert len(storage.images) == 1

    # Replace with JPEG -> old image deleted from storage.
    second = client.post(
        f"/api/organisations/{org_a}/logo/upload",
        headers=a_headers,
        files={"file": ("logo.jpg", SAMPLE_JPEG, "image/jpeg")},
    )
    assert second.status_code == 200
    assert second.json()["logo_url"] != first_url
    assert len(storage.images) == 1

    # Replace with WebP works too.
    third = client.post(
        f"/api/organisations/{org_a}/logo/upload",
        headers=a_headers,
        files={"file": ("logo.webp", SAMPLE_WEBP, "image/webp")},
    )
    assert third.status_code == 200
    assert len(storage.images) == 1

    # Delete clears logo_url and deletes asset.
    deleted = client.delete(f"/api/organisations/{org_a}/logo/del", headers=a_headers)
    assert deleted.status_code == 200
    assert deleted.json()["logo_url"] is None
    assert len(storage.images) == 0
