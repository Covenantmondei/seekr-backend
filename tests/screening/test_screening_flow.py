import io
import uuid

from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts.models import User
from applicants.models import ApplicantProfile, Resume
from applicants.service import DOCX_CONTENT_TYPE
from applications.models import Application, ApplicationStageHistory, ApplicationStatus
from conftest import CapturingMailer, InMemoryFileStorage
from jobs.models import EmploymentType, Job, JobStatus
from notifications.models import Notification
from organisations.models import (
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)
from screening.ai.base import PermanentAIError, RetryableAIError, ScreeningPromptInput
from screening.models import EvaluationStatus
from screening.schemas import (
    AIScreeningResult,
    EvaluationOverrideRequest,
    RelevantExperienceItem,
    ScreeningRecommendation,
)
from screening.service import (
    create_pending_evaluation,
    enqueue_evaluation,
    run_cv_evaluation,
)


def _make_docx(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class FakeAIProvider:
    model_name = "fake-gemini-2.5-flash"

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def evaluate_cv(
        self,
        prompt_input: ScreeningPromptInput,
    ) -> tuple[AIScreeningResult, dict]:
        self.calls += 1
        assert "UNTRUSTED USER DATA" in prompt_input.system_instruction
        if self.error is not None:
            raise self.error
        result = AIScreeningResult(
            overall_score=86.0,
            identified_skills=["Python", "FastAPI"],
            relevant_experience=[
                RelevantExperienceItem(
                    role="Backend Engineer",
                    company="TechCorp",
                    duration="4 years",
                    relevance_note="Direct FastAPI experience.",
                )
            ],
            qualifications_assessment="Strong match.",
            missing_requirements=["Kubernetes"],
            strengths=["Solid Python backend experience"],
            skill_gaps=["Kubernetes"],
            summary="Recommended for recruiter review.",
            recommendation=ScreeningRecommendation.STRONG_MATCH,
        )
        return result, result.model_dump(mode="json")


def _seed_screening_scenario(
    db: Session,
    storage: InMemoryFileStorage,
    *,
    ai_consent: bool = True,
    ai_screening_enabled: bool = True,
    cv_text: str = "Ada Lovelace — Senior Python Backend Engineer with 5 years of FastAPI.",
) -> tuple[Organisation, User, User, Application, Resume]:
    owner = User(
        email=f"owner-{uuid.uuid4().hex[:6]}@acme.com", password_hash="x", full_name="Owner"
    )
    applicant_user = User(
        email=f"app-{uuid.uuid4().hex[:6]}@example.com",
        password_hash="x",
        full_name="Ada Applicant",
    )
    db.add_all([owner, applicant_user])
    db.flush()

    org = Organisation(
        name="Acme AI",
        slug=f"acme-ai-{uuid.uuid4().hex[:6]}",
        status=OrganisationStatus.VERIFIED,
    )
    db.add(org)
    db.flush()

    db.add(
        OrganisationMember(organisation_id=org.id, user_id=owner.id, role=OrganisationRole.OWNER)
    )
    profile = ApplicantProfile(user_id=applicant_user.id)
    db.add(profile)
    db.flush()

    job = Job(
        organisation_id=org.id,
        created_by_user_id=owner.id,
        title="Senior Python Engineer",
        description="Build scalable APIs with FastAPI.",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
        ai_screening_enabled=ai_screening_enabled,
        screening_criteria={"min_years_experience": 3},
    )
    db.add(job)
    db.flush()

    docx_bytes = _make_docx(cv_text)
    asset = storage.save_document(
        f"resumes/{profile.id}/{uuid.uuid4()}.docx",
        docx_bytes,
        DOCX_CONTENT_TYPE,
    )
    resume = Resume(
        applicant_profile_id=profile.id,
        title="Ada CV",
        original_filename="ada.docx",
        storage_key=asset.key,
        content_type=DOCX_CONTENT_TYPE,
        file_size_bytes=len(docx_bytes),
        checksum_sha256="abc123",
        version=1,
    )
    db.add(resume)
    db.flush()

    application = Application(
        job_id=job.id,
        applicant_profile_id=profile.id,
        resume_id=resume.id,
        status=ApplicationStatus.SCREENING_PENDING
        if (ai_consent and ai_screening_enabled)
        else ApplicationStatus.AWAITING_RECRUITER_REVIEW,
        ai_consent=ai_consent,
    )
    db.add(application)
    db.commit()
    return org, owner, applicant_user, application, resume


def test_screening_success_caches_text_notifies_and_moves_to_review(
    test_db_session: Session,
    storage: InMemoryFileStorage,
    mailer: CapturingMailer,
) -> None:
    org, owner, _applicant, application, resume = _seed_screening_scenario(test_db_session, storage)
    evaluation = create_pending_evaluation(test_db_session, application, application.job)
    test_db_session.commit()

    provider = FakeAIProvider()
    done = run_cv_evaluation(
        test_db_session,
        evaluation.id,
        storage=storage,
        ai_provider=provider,
        mailer=mailer,
    )
    assert done is not None
    assert done.status == EvaluationStatus.COMPLETED
    assert done.overall_score == 86.0
    assert done.recommendation == "strong_match"
    assert done.model_name == "fake-gemini-2.5-flash"
    assert done.prompt_version == "v1"
    assert done.criteria_snapshot is not None
    assert done.criteria_snapshot["job_title"] == "Senior Python Engineer"
    assert done.attempt_count == 1
    assert done.completed_at is not None

    # CV extracted text cached on resume row.
    test_db_session.refresh(resume)
    assert resume.extracted_text is not None and "FastAPI" in resume.extracted_text

    # Application moved to awaiting_recruiter_review (never auto-shortlisted/rejected).
    test_db_session.refresh(application)
    assert application.status == ApplicationStatus.AWAITING_RECRUITER_REVIEW
    history = test_db_session.scalars(
        select(ApplicationStageHistory).where(
            ApplicationStageHistory.application_id == application.id
        )
    ).all()
    assert [h.to_status for h in history] == [
        ApplicationStatus.SCREENING_IN_PROGRESS,
        ApplicationStatus.AWAITING_RECRUITER_REVIEW,
    ]

    # Recruiter received in-app notification + email.
    notifications = test_db_session.scalars(
        select(Notification).where(Notification.user_id == owner.id)
    ).all()
    assert len(notifications) == 1
    assert notifications[0].event_type == "cv_screening_completed"
    assert len(mailer.messages) == 1
    assert mailer.messages[0].to == owner.email


def test_screening_failures_always_fall_back_to_manual_review(
    test_db_session: Session,
    storage: InMemoryFileStorage,
    mailer: CapturingMailer,
) -> None:
    _org, owner, _applicant, application, _resume = _seed_screening_scenario(
        test_db_session, storage
    )
    eval_row = create_pending_evaluation(test_db_session, application, application.job)
    test_db_session.commit()

    # Transient error on non-final attempt raises for Celery retry.
    transient = FakeAIProvider(error=RetryableAIError("429 rate limit"))
    try:
        run_cv_evaluation(
            test_db_session,
            eval_row.id,
            storage=storage,
            ai_provider=transient,
            mailer=mailer,
            raise_on_retryable=True,
            is_final_attempt=False,
        )
        raise AssertionError("Expected RetryableAIError")
    except RetryableAIError:
        pass
    test_db_session.refresh(eval_row)
    assert eval_row.status == EvaluationStatus.PENDING

    # Permanent error marks FAILED and moves application to awaiting_recruiter_review.
    permanent = FakeAIProvider(error=PermanentAIError("Bad schema"))
    failed = run_cv_evaluation(
        test_db_session,
        eval_row.id,
        storage=storage,
        ai_provider=permanent,
        mailer=mailer,
    )
    assert failed is not None
    assert failed.status == EvaluationStatus.FAILED
    assert failed.failure_reason == "Bad schema"
    test_db_session.refresh(application)
    assert application.status == ApplicationStatus.AWAITING_RECRUITER_REVIEW

    notes = test_db_session.scalars(
        select(Notification).where(Notification.user_id == owner.id)
    ).all()
    assert len(notes) == 1
    assert notes[0].event_type == "cv_screening_failed"


def test_enqueue_without_redis_falls_back_cleanly(
    test_db_session: Session,
    storage: InMemoryFileStorage,
    monkeypatch,
) -> None:
    from core import config

    monkeypatch.setattr(config.get_settings(), "redis_url", "")
    monkeypatch.setattr(config.get_settings(), "celery_task_always_eager", False)

    _org, _owner, _applicant, application, _resume = _seed_screening_scenario(
        test_db_session, storage
    )
    eval_row = create_pending_evaluation(test_db_session, application, application.job)
    test_db_session.commit()

    enqueue_evaluation(test_db_session, eval_row.id)
    test_db_session.refresh(eval_row)
    test_db_session.refresh(application)
    assert eval_row.status == EvaluationStatus.FAILED
    assert "REDIS_URL" in (eval_row.failure_reason or "")
    assert application.status == ApplicationStatus.AWAITING_RECRUITER_REVIEW


def test_screening_endpoints_list_detail_retry_override_and_isolation(
    client: TestClient,
    test_db_session: Session,
    storage: InMemoryFileStorage,
    mailer: CapturingMailer,
    monkeypatch,
) -> None:
    from core import config

    monkeypatch.setattr(config.get_settings(), "redis_url", "")
    monkeypatch.setattr(config.get_settings(), "celery_task_always_eager", False)

    # Register Org A owner + Org B owner.
    org_a_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "ownera@screen.com",
            "password": "Password123!",
            "full_name": "Owner A",
            "organisation_name": "Screen Org A",
        },
    ).json()
    a_headers = {"Authorization": f"Bearer {org_a_resp['tokens']['access_token']}"}
    org_a_id = org_a_resp["organisation"]["organisation_id"]

    org_b_resp = client.post(
        "/api/auth/register/organisation",
        json={
            "email": "ownerb@screen.com",
            "password": "Password123!",
            "full_name": "Owner B",
            "organisation_name": "Screen Org B",
        },
    ).json()
    b_headers = {"Authorization": f"Bearer {org_b_resp['tokens']['access_token']}"}
    org_b_id = org_b_resp["organisation"]["organisation_id"]

    # Seed verified job + application + completed evaluation in Org A.
    org_a = test_db_session.get(Organisation, uuid.UUID(org_a_id))
    assert org_a is not None
    org_a.status = OrganisationStatus.VERIFIED
    job = Job(
        organisation_id=org_a.id,
        title="Backend Dev",
        description="FastAPI APIs",
        employment_type=EmploymentType.FULL_TIME,
        status=JobStatus.PUBLISHED,
        ai_screening_enabled=True,
    )
    app_user = User(email="cand@screen.com", password_hash="x", full_name="Cand User")
    test_db_session.add_all([job, app_user])
    test_db_session.flush()
    profile = ApplicantProfile(user_id=app_user.id)
    test_db_session.add(profile)
    test_db_session.flush()
    docx_bytes = _make_docx("Experienced Python FastAPI engineer with PostgreSQL skills.")
    asset = storage.save_document(
        f"resumes/{profile.id}/{uuid.uuid4()}.docx", docx_bytes, DOCX_CONTENT_TYPE
    )
    resume = Resume(
        applicant_profile_id=profile.id,
        title="CV",
        original_filename="cv.docx",
        storage_key=asset.key,
        content_type=DOCX_CONTENT_TYPE,
        file_size_bytes=len(docx_bytes),
        checksum_sha256="hash",
        version=1,
    )
    test_db_session.add(resume)
    test_db_session.flush()
    application = Application(
        job_id=job.id,
        applicant_profile_id=profile.id,
        resume_id=resume.id,
        status=ApplicationStatus.SCREENING_PENDING,
        ai_consent=True,
    )
    test_db_session.add(application)
    test_db_session.flush()
    eval_1 = create_pending_evaluation(test_db_session, application, job)
    test_db_session.commit()

    run_cv_evaluation(
        test_db_session,
        eval_1.id,
        storage=storage,
        ai_provider=FakeAIProvider(),
        mailer=mailer,
    )

    base_url = f"/api/organisations/{org_a_id}/applications/{application.id}/evaluations"

    # Org B cannot view Org A's evaluations.
    assert (
        client.get(
            f"/api/organisations/{org_b_id}/applications/{application.id}/evaluations/all",
            headers=b_headers,
        ).status_code
        == 404
    )

    listed = client.get(f"{base_url}/all", headers=a_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    detail = client.get(f"{base_url}/{eval_1.id}/detail", headers=a_headers)
    assert detail.status_code == 200
    assert detail.json()["overall_score"] == 86.0

    # Override preserves original AI recommendation.
    overridden = client.patch(
        f"{base_url}/{eval_1.id}/override",
        headers=a_headers,
        json=EvaluationOverrideRequest(
            recommendation=ScreeningRecommendation.PARTIAL_MATCH,
            reason="Missing required cloud architecture experience.",
        ).model_dump(mode="json"),
    )
    assert overridden.status_code == 200
    assert overridden.json()["recommendation"] == "strong_match"
    assert overridden.json()["recruiter_override_recommendation"] == "partial_match"
    assert overridden.json()["overridden_by_user_id"] is not None

    # Retry creates a SECOND evaluation row (preserving eval_1 history).
    retried = client.post(f"{base_url}/retry", headers=a_headers)
    assert retried.status_code == 202
    assert retried.json()["id"] != str(eval_1.id)
    assert len(client.get(f"{base_url}/all", headers=a_headers).json()) == 2
