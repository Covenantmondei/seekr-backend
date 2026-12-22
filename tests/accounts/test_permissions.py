import uuid
from collections.abc import Generator

from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.dependencies import (
    require_applicant,
    require_org_role,
    require_platform_admin,
)
from accounts.models import User
from applicants.models import ApplicantProfile
from core.dependencies import get_db
from main import create_app
from organisations.models import OrganisationMember, OrganisationRole


def _build_test_client_with_protected_routes(db: Session) -> TestClient:
    app = create_app()
    probe = APIRouter(prefix="/api/_probe")

    @probe.get("/admin")
    def _admin(user: User = Depends(require_platform_admin)) -> dict:
        return {"user_id": str(user.id)}

    @probe.get("/applicant")
    def _applicant(profile: ApplicantProfile = Depends(require_applicant)) -> dict:
        return {"profile_id": str(profile.id)}

    @probe.get("/orgs/{org_id}/manage")
    def _org_manage(
        member: OrganisationMember = Depends(
            require_org_role(OrganisationRole.OWNER, OrganisationRole.ADMIN)
        ),
    ) -> dict:
        return {"role": member.role.value}

    app.include_router(probe)

    def _override_get_db() -> Generator[Session]:
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app)


def test_role_and_permission_dependencies(test_db_session: Session) -> None:
    with _build_test_client_with_protected_routes(test_db_session) as client:
        applicant = client.post(
            "/api/auth/register/applicant",
            json={"email": "app@example.com", "password": "Password123!", "full_name": "App User"},
        ).json()
        app_headers = {"Authorization": f"Bearer {applicant['tokens']['access_token']}"}

        owner = client.post(
            "/api/auth/register/organisation",
            json={
                "email": "owner@example.com",
                "password": "Password123!",
                "full_name": "Org Owner",
                "organisation_name": "Acme Inc",
            },
        ).json()
        owner_headers = {"Authorization": f"Bearer {owner['tokens']['access_token']}"}
        org_id = owner["organisation"]["organisation_id"]

        # Platform admin blocked until promoted
        assert client.get("/api/_probe/admin", headers=app_headers).status_code == 403
        user = test_db_session.scalar(select(User).where(User.email == "app@example.com"))
        assert user is not None
        user.is_platform_admin = True
        test_db_session.commit()
        assert client.get("/api/_probe/admin", headers=app_headers).status_code == 200

        # Applicant profile required
        assert client.get("/api/_probe/applicant", headers=app_headers).status_code == 200
        assert client.get("/api/_probe/applicant", headers=owner_headers).status_code == 403

        # Org tenant isolation & role check
        assert (
            client.get(f"/api/_probe/orgs/{org_id}/manage", headers=owner_headers).status_code
            == 200
        )
        assert (
            client.get(f"/api/_probe/orgs/{org_id}/manage", headers=app_headers).status_code == 403
        )
        assert (
            client.get(f"/api/_probe/orgs/{uuid.uuid4()}/manage", headers=owner_headers).status_code
            == 403
        )

        paths = client.get("/openapi.json").json()["paths"]
        assert paths["/api/_probe/admin"]["get"]["security"] == [{"PermissionAuth": []}]
        assert paths["/api/_probe/applicant"]["get"]["security"] == [{"PermissionAuth": []}]
        assert paths["/api/_probe/orgs/{org_id}/manage"]["get"]["security"] == [
            {"PermissionAuth": []}
        ]
