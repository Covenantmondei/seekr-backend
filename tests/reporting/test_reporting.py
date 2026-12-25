import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from accounts.models import User
from applicants.models import ApplicantProfile, Resume
from applications.models import Application, ApplicationStatus
from jobs.models import EmploymentType, Job, JobStatus
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)


def test_reporting_overview_job_breakdown_and_permissions(
    client: TestClient,
    test_db_session: Session,
) -> None:
    owner_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "owner@report.com",
            "password": "Password123!",
            "full_name": "Owner",
            "organisation_name": "Report Co",
        },
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_resp['tokens']['access_token']}"}
    org_id = uuid.UUID(owner_resp["organisation"]["organisation_id"])
    org = test_db_session.get(Organisation, org_id)
    assert org is not None
    org.status = OrganisationStatus.VERIFIED

    other_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "other@report.com",
            "password": "Password123!",
            "full_name": "Other",
            "organisation_name": "Other Co",
        },
    ).json()
    other_headers = {"Authorization": f"Bearer {other_resp['tokens']['access_token']}"}

    int_resp = client.post(
        "/api/auth/register/applicant",
        json={"email": "int@report.com", "password": "Password123!", "full_name": "Int"},
    ).json()
    int_headers = {"Authorization": f"Bearer {int_resp['tokens']['access_token']}"}
    test_db_session.add(
        OrganisationMember(
            organisation_id=org_id,
            user_id=uuid.UUID(int_resp["user"]["id"]),
            role=OrganisationRole.INTERVIEWER,
        )
    )

    job1 = Job(
        organisation_id=org_id,
        title="Backend Engineer",
        description="APIs",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
    )
    job2 = Job(
        organisation_id=org_id,
        title="Draft Role",
        description="Soon",
        employment_type=EmploymentType.CONTRACT,
        status=JobStatus.DRAFT,
    )
    job3 = Job(
        organisation_id=org_id,
        title="Closed Role",
        description="Done",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.CLOSED,
    )
    test_db_session.add_all([job1, job2, job3])
    test_db_session.flush()

    for idx, st in enumerate(
        (ApplicationStatus.SUBMITTED, ApplicationStatus.SHORTLISTED, ApplicationStatus.SHORTLISTED)
    ):
        u = User(email=f"cand{idx}@report.com", password_hash="x", full_name=f"Cand {idx}")
        test_db_session.add(u)
        test_db_session.flush()
        p = ApplicantProfile(user_id=u.id)
        test_db_session.add(p)
        test_db_session.flush()
        r = Resume(
            applicant_profile_id=p.id,
            title="CV",
            original_filename="cv.pdf",
            storage_key=f"test/{uuid.uuid4()}.pdf",
            content_type="application/pdf",
            file_size_bytes=50,
            checksum_sha256="abc",
            version=1,
        )
        test_db_session.add(r)
        test_db_session.flush()
        test_db_session.add(
            Application(job_id=job1.id, applicant_profile_id=p.id, resume_id=r.id, status=st)
        )
    test_db_session.commit()

    # Access guards: interviewer & other org get 403.
    assert (
        client.get(f"/api/organisations/{org_id}/reports/overview", headers=int_headers).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/organisations/{org_id}/reports/overview", headers=other_headers
        ).status_code
        == 403
    )

    overview = client.get(f"/api/organisations/{org_id}/reports/overview", headers=owner_headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["total_vacancies"] == 3
    assert body["active_vacancies"] == 1
    assert body["vacancies_by_status"] == {
        "draft": 1,
        "published": 1,
        "paused": 0,
        "closed": 1,
    }
    assert body["total_applications"] == 3
    assert len(body["applications_per_job"]) == 3
    assert body["applications_per_job"][0]["job_id"] == str(job1.id)
    assert body["applications_per_job"][0]["application_count"] == 3
    assert len(body["applicants_per_stage"]) == 11
    assert body["applicants_per_stage"]["submitted"] == 1
    assert body["applicants_per_stage"]["shortlisted"] == 2
    assert body["applicants_per_stage"]["hired"] == 0

    job_report = client.get(
        f"/api/organisations/{org_id}/reports/jobs/{job1.id}", headers=owner_headers
    )
    assert job_report.status_code == 200
    assert job_report.json()["total_applications"] == 3
    assert job_report.json()["applicants_per_stage"]["shortlisted"] == 2
    assert (
        client.get(
            f"/api/organisations/{org_id}/reports/jobs/{uuid.uuid4()}", headers=owner_headers
        ).status_code
        == 404
    )
