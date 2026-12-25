"""
Usage:
   uv run python scripts/seed_demo.py
"""

import os
import sys
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sqlalchemy import select  # noqa: E402

from accounts.models import User  # noqa: E402
from applicants.models import (  # noqa: E402
    ApplicantProfile,
    ApplicantSkill,
    Certification,
    Education,
    Resume,
    WorkExperience,
)
from applications.models import (  # noqa: E402
    Application,
    ApplicationStageHistory,
    ApplicationStatus,
)
from core.config import get_settings  # noqa: E402
from core.database import SessionLocal, utcnow  # noqa: E402
from core.models import load_all_models  # noqa: E402
from core.security import hash_password  # noqa: E402
from jobs.models import EmploymentType, Job, JobSkill, JobStatus, Skill  # noqa: E402
from notifications.models import Notification  # noqa: E402
from organisations.models import (  # noqa: E402
    Organisation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)

DEMO_PASSWORD = "DemoPassword123!"


def _get_or_create_user(
    db,
    *,
    email: str,
    full_name: str,
    phone: str | None = None,
    is_platform_admin: bool = False,
) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user is not None:
        return user
    user = User(
        email=email,
        password_hash=hash_password(DEMO_PASSWORD),
        full_name=full_name,
        phone=phone,
        is_platform_admin=is_platform_admin,
    )
    db.add(user)
    db.flush()
    return user


def _get_or_create_org(
    db,
    *,
    name: str,
    slug: str,
    status: OrganisationStatus,
    is_personal: bool = False,
    industry: str | None = None,
    location: str | None = None,
    description: str | None = None,
) -> Organisation:
    org = db.scalar(select(Organisation).where(Organisation.slug == slug))
    if org is not None:
        return org
    org = Organisation(
        name=name,
        slug=slug,
        status=status,
        is_personal=is_personal,
        industry=industry,
        location=location,
        description=description,
        verified_at=utcnow() if status == OrganisationStatus.VERIFIED else None,
    )
    db.add(org)
    db.flush()
    return org


def _ensure_member(db, org_id: uuid.UUID, user_id: uuid.UUID, role: OrganisationRole) -> None:
    existing = db.scalar(
        select(OrganisationMember).where(
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.user_id == user_id,
        )
    )
    if existing is None:
        db.add(OrganisationMember(organisation_id=org_id, user_id=user_id, role=role))
        db.flush()


def _get_or_create_skill(db, display_name: str) -> Skill:
    norm = display_name.strip().lower()
    skill = db.scalar(select(Skill).where(Skill.name == norm))
    if skill is not None:
        return skill
    skill = Skill(name=norm, display_name=display_name.strip())
    db.add(skill)
    db.flush()
    return skill


def _ensure_job_skill(db, job_id: uuid.UUID, skill_id: uuid.UUID, is_required: bool) -> None:
    existing = db.scalar(
        select(JobSkill).where(JobSkill.job_id == job_id, JobSkill.skill_id == skill_id)
    )
    if existing is None:
        db.add(JobSkill(job_id=job_id, skill_id=skill_id, is_required=is_required))
        db.flush()


def seed() -> None:
    settings = get_settings()
    if settings.environment == "prod" and os.environ.get("ALLOW_PROD_SEED") != "1":
        raise RuntimeError("Refusing to seed demo data in production (set ALLOW_PROD_SEED=1).")

    load_all_models()
    now = utcnow()

    with SessionLocal() as db:
        admin = _get_or_create_user(
            db,
            email="admin@seekr.demo",
            full_name="Platform Admin",
            is_platform_admin=True,
        )
        owner = _get_or_create_user(
            db, email="owner@acmelabs.demo", full_name="Maya Owner", phone="+447700900001"
        )
        recruiter = _get_or_create_user(
            db, email="recruiter@acmelabs.demo", full_name="Liam Recruiter", phone="+447700900002"
        )
        interviewer = _get_or_create_user(
            db,
            email="interviewer@acmelabs.demo",
            full_name="Noah Interviewer",
            phone="+447700900003",
        )
        solo_recruiter = _get_or_create_user(
            db, email="solo@recruiter.demo", full_name="Priya Independent"
        )
        applicant_user = _get_or_create_user(
            db, email="ada@applicant.demo", full_name="Ada Lovelace", phone="+447700900099"
        )

        acme = _get_or_create_org(
            db,
            name="Acme Labs",
            slug="acme-labs-demo",
            status=OrganisationStatus.VERIFIED,
            industry="Software",
            location="London, UK",
            description="Demo verified organisation showcasing Seekr RMS workflows.",
        )
        _ensure_member(db, acme.id, owner.id, OrganisationRole.OWNER)
        _ensure_member(db, acme.id, recruiter.id, OrganisationRole.RECRUITER)
        _ensure_member(db, acme.id, interviewer.id, OrganisationRole.INTERVIEWER)

        solo_org = _get_or_create_org(
            db,
            name="Priya Independent",
            slug="priya-independent-demo",
            status=OrganisationStatus.PENDING,
            is_personal=True,
        )
        _ensure_member(db, solo_org.id, solo_recruiter.id, OrganisationRole.OWNER)

        skills = {
            name: _get_or_create_skill(db, name)
            for name in ("Python", "FastAPI", "PostgreSQL", "Docker", "Redis", "TypeScript")
        }

        pub_job = db.scalar(
            select(Job).where(
                Job.organisation_id == acme.id,
                Job.title == "Senior Python Backend Engineer",
            )
        )
        if pub_job is None:
            pub_job = Job(
                organisation_id=acme.id,
                created_by_user_id=owner.id,
                title="Senior Python Backend Engineer",
                description="Design and build scalable FastAPI services and async workers.",
                responsibilities="Own API architecture, code reviews, and reliability.",
                qualifications="3+ years with Python, SQLAlchemy, and REST APIs.",
                experience_level="Senior",
                employment_type=EmploymentType.FULL_TIME,
                salary_min=Decimal("75000"),
                salary_max=Decimal("95000"),
                salary_currency="GBP",
                location="London, UK",
                is_remote=True,
                application_deadline=now + timedelta(days=30),
                status=JobStatus.PUBLISHED,
                published_at=now,
                ai_screening_enabled=True,
                screening_criteria={
                    "min_years_experience": 3,
                    "focus_areas": ["FastAPI", "Relational databases", "Async queues"],
                },
            )
            db.add(pub_job)
            db.flush()
            _ensure_job_skill(db, pub_job.id, skills["Python"].id, True)
            _ensure_job_skill(db, pub_job.id, skills["FastAPI"].id, True)
            _ensure_job_skill(db, pub_job.id, skills["PostgreSQL"].id, True)
            _ensure_job_skill(db, pub_job.id, skills["Redis"].id, False)

        draft_job = db.scalar(
            select(Job).where(
                Job.organisation_id == acme.id,
                Job.title == "Frontend Engineer (TypeScript)",
            )
        )
        if draft_job is None:
            draft_job = Job(
                organisation_id=acme.id,
                created_by_user_id=recruiter.id,
                title="Frontend Engineer (TypeScript)",
                description="Build responsive hiring dashboards for recruiters and applicants.",
                employment_type=EmploymentType.FULL_TIME,
                location="Remote",
                is_remote=True,
                status=JobStatus.DRAFT,
            )
            db.add(draft_job)
            db.flush()
            _ensure_job_skill(db, draft_job.id, skills["TypeScript"].id, True)

        profile = db.scalar(
            select(ApplicantProfile).where(ApplicantProfile.user_id == applicant_user.id)
        )
        if profile is None:
            profile = ApplicantProfile(
                user_id=applicant_user.id,
                headline="Senior Backend Engineer | Python & FastAPI",
                summary="Building reliable distributed backends and developer platforms.",
                location="London, UK",
                years_of_experience=5,
            )
            db.add(profile)
            db.flush()
            db.add(
                Education(
                    applicant_profile_id=profile.id,
                    institution="University of London",
                    degree="BSc Computer Science",
                    start_date=date(2016, 9, 1),
                    end_date=date(2019, 6, 30),
                )
            )
            db.add(
                WorkExperience(
                    applicant_profile_id=profile.id,
                    company="Analytical Engines Ltd",
                    title="Backend Engineer",
                    start_date=date(2021, 1, 1),
                    is_current=True,
                    description="Led FastAPI migration and Celery task pipeline.",
                )
            )
            db.add(
                Certification(
                    applicant_profile_id=profile.id,
                    name="AWS Certified Solutions Architect",
                    issuing_organization="Amazon Web Services",
                    issue_date=date(2023, 4, 15),
                )
            )
            db.add(
                ApplicantSkill(
                    applicant_profile_id=profile.id,
                    skill_id=skills["Python"].id,
                    proficiency="expert",
                )
            )
            db.add(
                ApplicantSkill(
                    applicant_profile_id=profile.id,
                    skill_id=skills["FastAPI"].id,
                    proficiency="advanced",
                )
            )

        resume = db.scalar(
            select(Resume).where(
                Resume.applicant_profile_id == profile.id,
                Resume.version == 1,
            )
        )
        if resume is None:
            resume = Resume(
                applicant_profile_id=profile.id,
                version=1,
                title="Ada Lovelace — Backend CV",
                original_filename="ada_lovelace_cv.pdf",
                content_type="application/pdf",
                file_size_bytes=2048,
                storage_key="demo/resumes/ada_lovelace_cv.pdf",
                checksum_sha256="0" * 64,
                extracted_text=(
                    "Ada Lovelace — Senior Python Backend Engineer with 5 years of experience "
                    "in FastAPI, PostgreSQL, Redis, Docker, and Celery."
                ),
            )
            db.add(resume)
            db.flush()

        app_row = db.scalar(
            select(Application).where(
                Application.job_id == pub_job.id,
                Application.applicant_profile_id == profile.id,
            )
        )
        if app_row is None:
            app_row = Application(
                job_id=pub_job.id,
                applicant_profile_id=profile.id,
                resume_id=resume.id,
                status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                cover_letter="Excited to help build the Seekr backend platform.",
                ai_consent=True,
                ai_consent_at=now,
                submitted_at=now,
            )
            db.add(app_row)
            db.flush()
            db.add(
                ApplicationStageHistory(
                    application_id=app_row.id,
                    from_status=None,
                    to_status=ApplicationStatus.SUBMITTED,
                    changed_by_user_id=applicant_user.id,
                    reason="Demo application submitted",
                )
            )
            db.add(
                ApplicationStageHistory(
                    application_id=app_row.id,
                    from_status=ApplicationStatus.SUBMITTED,
                    to_status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    changed_by_user_id=None,
                    reason="Ready for recruiter review",
                )
            )

        existing_note = db.scalar(
            select(Notification).where(
                Notification.user_id == owner.id,
                Notification.event_type == "organisation_verified",
            )
        )
        if existing_note is None:
            db.add(
                Notification(
                    user_id=owner.id,
                    event_type="organisation_verified",
                    title="Organisation verified: Acme Labs",
                    body="Acme Labs has been verified and can publish job vacancies.",
                    payload={"organisation_id": str(acme.id)},
                )
            )

        demo_accounts = (
            ("Platform Admin", admin.email),
            ("Acme Owner", owner.email),
            ("Acme Recruiter", recruiter.email),
            ("Acme Interviewer", interviewer.email),
            ("Independent Recruiter", solo_recruiter.email),
            ("Applicant", applicant_user.email),
        )
        db.commit()

    print("Demo data seeded successfully.")
    print(f"Password for all demo accounts: {DEMO_PASSWORD}")
    for label, email in demo_accounts:
        print(f"  - {label:22s}: {email}")


if __name__ == "__main__":
    seed()
