import io
import zipfile

from fastapi.testclient import TestClient

from core.config import get_settings

SAMPLE_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def make_sample_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<w:document><w:body/></w:document>")
    return buf.getvalue()


def _register_applicant(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post(
        "/api/auth/register/applicant",
        json={"email": email, "password": "Password123!", "full_name": "CV Tester"},
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['tokens']['access_token']}"}


def test_resume_upload_versioning_validation_download_and_soft_delete(
    client: TestClient,
) -> None:
    ada = _register_applicant(client, "ada@example.com")
    bob = _register_applicant(client, "bob@example.com")

    # Upload PDF v1.
    v1 = client.post(
        "/api/applicants/me/resumes/upload",
        headers=ada,
        data={"title": "Backend CV"},
        files={"file": ("ada_cv.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert v1.status_code == 201, v1.text
    assert v1.json()["version"] == 1
    assert v1.json()["title"] == "Backend CV"
    assert v1.json()["is_deleted"] is False
    v1_id = v1.json()["id"]

    # Upload DOCX v2.
    docx_bytes = make_sample_docx()
    v2 = client.post(
        "/api/applicants/me/resumes/upload",
        headers=ada,
        files={
            "file": (
                "ada_cv_v2.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert v2.status_code == 201, v2.text
    assert v2.json()["version"] == 2

    # Reject empty, spoofed PDF, fake DOCX, unsupported extension, and oversized files.
    assert (
        client.post(
            "/api/applicants/me/resumes/upload",
            headers=ada,
            files={"file": ("empty.pdf", b"", "application/pdf")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/applicants/me/resumes/upload",
            headers=ada,
            files={"file": ("fake.pdf", b"not really a pdf", "application/pdf")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/applicants/me/resumes/upload",
            headers=ada,
            files={"file": ("fake.docx", b"PK\x03\x04notzip", "application/octet-stream")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/applicants/me/resumes/upload",
            headers=ada,
            files={"file": ("script.exe", b"MZ1234", "application/octet-stream")},
        ).status_code
        == 400
    )

    oversized = SAMPLE_PDF + (b"0" * (get_settings().max_resume_size_bytes + 1))
    too_big = client.post(
        "/api/applicants/me/resumes/upload",
        headers=ada,
        files={"file": ("huge.pdf", oversized, "application/pdf")},
    )
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "FILE_TOO_LARGE"

    # Download works for owner with nosniff + attachment; blocked for another user.
    downloaded = client.get(f"/api/applicants/me/resumes/{v1_id}/download", headers=ada)
    assert downloaded.status_code == 200
    assert downloaded.content == SAMPLE_PDF
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in downloaded.headers["content-disposition"]
    assert (
        client.get(f"/api/applicants/me/resumes/{v1_id}/download", headers=bob).status_code == 404
    )

    # Soft delete hides CV from active list and download, while next upload becomes v3.
    deleted = client.delete(f"/api/applicants/me/resumes/{v1_id}/del", headers=ada)
    assert deleted.status_code == 200
    assert client.get(f"/api/applicants/me/resumes/{v1_id}/detail", headers=ada).status_code == 404
    listed = client.get("/api/applicants/me/resumes/list", headers=ada).json()
    assert len(listed) == 1 and listed[0]["version"] == 2

    v3 = client.post(
        "/api/applicants/me/resumes/upload",
        headers=ada,
        files={"file": ("ada_v3.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert v3.status_code == 201
    assert v3.json()["version"] == 3
