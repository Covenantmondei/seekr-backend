"""Idempotent demo seed script for local UI & API testing.

Populates rich test data across organisations, roles, invitations, jobs, skills,
applicants, resumes, all 11 application stages, AI CV evaluations (including a
recruiter override), interviews (all Google sync states + immutable feedback),
notifications, and audit logs. Never deletes or modifies existing non-demo rows.

Usage:
    uv run python scripts/seed_demo.py
"""

# ruff: noqa: E501

import os
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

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
from audit.models import AuditLog  # noqa: E402
from core.config import get_settings  # noqa: E402
from core.database import SessionLocal, utcnow  # noqa: E402
from core.models import load_all_models  # noqa: E402
from core.security import hash_password, hash_token  # noqa: E402
from interviews.models import (  # noqa: E402
    GoogleSyncStatus,
    Interview,
    InterviewFeedback,
    InterviewInterviewer,
    InterviewRecommendation,
    InterviewStatus,
    InterviewType,
)
from jobs.models import EmploymentType, Job, JobSkill, JobStatus, Skill  # noqa: E402
from notifications.models import Notification  # noqa: E402
from organisations.models import (  # noqa: E402
    InvitationStatus,
    Organisation,
    OrganisationInvitation,
    OrganisationMember,
    OrganisationRole,
    OrganisationStatus,
)
from screening.models import CVEvaluation, EvaluationStatus  # noqa: E402

DEMO_PASSWORD = "DemoPassword123!"


def _get_or_create_user(
    db: Session,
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
    db: Session,
    *,
    name: str,
    slug: str,
    status: OrganisationStatus,
    is_personal: bool = False,
    industry: str | None = None,
    location: str | None = None,
    website: str | None = None,
    description: str | None = None,
    verified_at: datetime | None = None,
    suspended_at: datetime | None = None,
    suspension_reason: str | None = None,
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
        website=website,
        description=description,
        verified_at=verified_at,
        suspended_at=suspended_at,
        suspension_reason=suspension_reason,
    )
    db.add(org)
    db.flush()
    return org


def _ensure_member(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID, role: OrganisationRole
) -> OrganisationMember:
    existing = db.scalar(
        select(OrganisationMember).where(
            OrganisationMember.organisation_id == org_id,
            OrganisationMember.user_id == user_id,
        )
    )
    if existing is not None:
        return existing
    member = OrganisationMember(organisation_id=org_id, user_id=user_id, role=role)
    db.add(member)
    db.flush()
    return member


def _ensure_invitation(
    db: Session,
    *,
    org_id: uuid.UUID,
    email: str,
    role: OrganisationRole,
    status: InvitationStatus,
    invited_by_user_id: uuid.UUID,
    expires_at: datetime,
    accepted_at: datetime | None = None,
) -> None:
    existing = db.scalar(
        select(OrganisationInvitation).where(
            OrganisationInvitation.organisation_id == org_id,
            OrganisationInvitation.email == email,
            OrganisationInvitation.status == status,
        )
    )
    if existing is not None:
        return
    token_seed = f"demo-invite:{org_id}:{email}:{status.value}"
    db.add(
        OrganisationInvitation(
            organisation_id=org_id,
            email=email,
            role=role,
            token_hash=hash_token(token_seed),
            status=status,
            invited_by_user_id=invited_by_user_id,
            expires_at=expires_at,
            accepted_at=accepted_at,
        )
    )
    db.flush()


def _get_or_create_skill(db: Session, display_name: str) -> Skill:
    norm = display_name.strip().lower()
    skill = db.scalar(select(Skill).where(Skill.name == norm))
    if skill is not None:
        return skill
    skill = Skill(name=norm, display_name=display_name.strip())
    db.add(skill)
    db.flush()
    return skill


def _ensure_job_skill(
    db: Session, job_id: uuid.UUID, skill_id: uuid.UUID, is_required: bool
) -> None:
    existing = db.scalar(
        select(JobSkill).where(JobSkill.job_id == job_id, JobSkill.skill_id == skill_id)
    )
    if existing is None:
        db.add(JobSkill(job_id=job_id, skill_id=skill_id, is_required=is_required))
        db.flush()


def _get_or_create_job(
    db: Session,
    *,
    org_id: uuid.UUID,
    created_by_user_id: uuid.UUID,
    title: str,
    description: str,
    employment_type: EmploymentType,
    status: JobStatus,
    skills: dict[str, Skill],
    required_skills: list[str],
    preferred_skills: list[str] | None = None,
    responsibilities: str | None = None,
    qualifications: str | None = None,
    experience_level: str | None = None,
    salary_min: Decimal | None = None,
    salary_max: Decimal | None = None,
    salary_currency: str | None = None,
    location: str | None = None,
    is_remote: bool = False,
    application_deadline: datetime | None = None,
    published_at: datetime | None = None,
    closed_at: datetime | None = None,
    ai_screening_enabled: bool = True,
    screening_criteria: dict[str, Any] | None = None,
) -> Job:
    job = db.scalar(select(Job).where(Job.organisation_id == org_id, Job.title == title))
    if job is not None:
        return job
    job = Job(
        organisation_id=org_id,
        created_by_user_id=created_by_user_id,
        title=title,
        description=description,
        responsibilities=responsibilities,
        qualifications=qualifications,
        experience_level=experience_level,
        employment_type=employment_type,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=salary_currency,
        location=location,
        is_remote=is_remote,
        application_deadline=application_deadline,
        status=status,
        published_at=published_at,
        closed_at=closed_at,
        ai_screening_enabled=ai_screening_enabled,
        screening_criteria=screening_criteria,
    )
    db.add(job)
    db.flush()
    for name in required_skills:
        _ensure_job_skill(db, job.id, skills[name].id, True)
    for name in preferred_skills or []:
        _ensure_job_skill(db, job.id, skills[name].id, False)
    return job


def _ensure_applicant_bundle(
    db: Session,
    *,
    email: str,
    full_name: str,
    phone: str,
    headline: str,
    summary: str,
    location: str,
    years_of_experience: int,
    linkedin_url: str,
    portfolio_url: str | None,
    skills: dict[str, Skill],
    skill_pairs: list[tuple[str, str]],
    education: tuple[str, str, str, date, date],
    work: tuple[str, str, str, date, date | None, bool, str],
    certification: tuple[str, str, date] | None,
    resume_title: str,
    resume_filename: str,
    resume_text: str,
    extra_deleted_resume: tuple[str, str] | None = None,
) -> tuple[User, ApplicantProfile, Resume]:
    user = _get_or_create_user(db, email=email, full_name=full_name, phone=phone)
    profile = db.scalar(select(ApplicantProfile).where(ApplicantProfile.user_id == user.id))
    if profile is None:
        profile = ApplicantProfile(
            user_id=user.id,
            headline=headline,
            summary=summary,
            location=location,
            years_of_experience=years_of_experience,
            linkedin_url=linkedin_url,
            portfolio_url=portfolio_url,
        )
        db.add(profile)
        db.flush()

        inst, deg, field, start_d, end_d = education
        db.add(
            Education(
                applicant_profile_id=profile.id,
                institution=inst,
                degree=deg,
                field_of_study=field,
                start_date=start_d,
                end_date=end_d,
            )
        )
        company, title, work_loc, w_start, w_end, is_current, w_desc = work
        db.add(
            WorkExperience(
                applicant_profile_id=profile.id,
                company=company,
                title=title,
                location=work_loc,
                start_date=w_start,
                end_date=w_end,
                is_current=is_current,
                description=w_desc,
            )
        )
        if certification is not None:
            c_name, c_org, c_date = certification
            db.add(
                Certification(
                    applicant_profile_id=profile.id,
                    name=c_name,
                    issuing_organization=c_org,
                    issue_date=c_date,
                )
            )
        for skill_name, proficiency in skill_pairs:
            db.add(
                ApplicantSkill(
                    applicant_profile_id=profile.id,
                    skill_id=skills[skill_name].id,
                    proficiency=proficiency,
                )
            )
        db.flush()

    active_version = 1
    if extra_deleted_resume is not None:
        del_title, del_filename = extra_deleted_resume
        deleted_cv = db.scalar(
            select(Resume).where(Resume.applicant_profile_id == profile.id, Resume.version == 1)
        )
        if deleted_cv is None:
            db.add(
                Resume(
                    applicant_profile_id=profile.id,
                    version=1,
                    title=del_title,
                    original_filename=del_filename,
                    content_type="application/pdf",
                    file_size_bytes=184320,
                    storage_key=f"demo/resumes/{profile.id}/{del_filename}",
                    checksum_sha256="1" * 64,
                    extracted_text=resume_text,
                    deleted_at=utcnow() - timedelta(days=5),
                )
            )
            db.flush()
        active_version = 2

    resume = db.scalar(
        select(Resume).where(
            Resume.applicant_profile_id == profile.id,
            Resume.version == active_version,
        )
    )
    if resume is None:
        resume = Resume(
            applicant_profile_id=profile.id,
            version=active_version,
            title=resume_title,
            original_filename=resume_filename,
            content_type="application/pdf",
            file_size_bytes=245760,
            storage_key=f"demo/resumes/{profile.id}/{resume_filename}",
            checksum_sha256=hash_token(f"{email}:{resume_filename}"),
            extracted_text=resume_text,
        )
        db.add(resume)
        db.flush()

    return user, profile, resume


def _ensure_application(
    db: Session,
    *,
    job: Job,
    profile: ApplicantProfile,
    applicant_user_id: uuid.UUID,
    resume: Resume,
    status: ApplicationStatus,
    ai_consent: bool,
    cover_letter: str,
    submitted_at: datetime,
    history_steps: list[tuple[ApplicationStatus | None, ApplicationStatus, uuid.UUID | None, str]],
    withdrawn_at: datetime | None = None,
) -> Application:
    app = db.scalar(
        select(Application).where(
            Application.job_id == job.id,
            Application.applicant_profile_id == profile.id,
        )
    )
    if app is not None:
        return app
    app = Application(
        job_id=job.id,
        applicant_profile_id=profile.id,
        resume_id=resume.id,
        status=status,
        cover_letter=cover_letter,
        ai_consent=ai_consent,
        ai_consent_at=submitted_at if ai_consent else None,
        submitted_at=submitted_at,
        withdrawn_at=withdrawn_at,
    )
    db.add(app)
    db.flush()

    for idx, (from_s, to_s, actor_id, reason) in enumerate(history_steps):
        db.add(
            ApplicationStageHistory(
                application_id=app.id,
                from_status=from_s,
                to_status=to_s,
                changed_by_user_id=actor_id
                if actor_id is not None
                else applicant_user_id
                if from_s is None
                else None,
                reason=reason,
                created_at=submitted_at + timedelta(hours=idx * 3),
            )
        )
    db.flush()
    return app


def _ensure_evaluation(
    db: Session,
    *,
    application: Application,
    status: EvaluationStatus,
    attempt_count: int = 1,
    overall_score: float | None = None,
    recommendation: str | None = None,
    summary: str | None = None,
    qualifications_assessment: str | None = None,
    identified_skills: list[str] | None = None,
    relevant_experience: list[dict[str, Any]] | None = None,
    missing_requirements: list[str] | None = None,
    strengths: list[str] | None = None,
    skill_gaps: list[str] | None = None,
    criteria_snapshot: dict[str, Any] | None = None,
    failure_reason: str | None = None,
    completed_at: datetime | None = None,
    override: tuple[str, str, uuid.UUID, datetime] | None = None,
) -> CVEvaluation:
    existing = db.scalar(
        select(CVEvaluation).where(
            CVEvaluation.application_id == application.id,
            CVEvaluation.status == status,
        )
    )
    if existing is not None:
        return existing

    ov_rec = ov_reason = ov_by = ov_at = None
    if override is not None:
        ov_rec, ov_reason, ov_by, ov_at = override

    evaluation = CVEvaluation(
        application_id=application.id,
        status=status,
        overall_score=overall_score,
        identified_skills=identified_skills,
        relevant_experience=relevant_experience,
        qualifications_assessment=qualifications_assessment,
        missing_requirements=missing_requirements,
        strengths=strengths,
        skill_gaps=skill_gaps,
        summary=summary,
        recommendation=recommendation,
        model_name="gemini-3.5-flash-lite" if status == EvaluationStatus.COMPLETED else None,
        prompt_version="v1",
        criteria_snapshot=criteria_snapshot,
        failure_reason=failure_reason,
        attempt_count=attempt_count,
        completed_at=completed_at,
        recruiter_override_recommendation=ov_rec,
        recruiter_override_reason=ov_reason,
        overridden_by_user_id=ov_by,
        overridden_at=ov_at,
    )
    db.add(evaluation)
    db.flush()
    return evaluation


def _ensure_interview(
    db: Session,
    *,
    application: Application,
    scheduled_by_user_id: uuid.UUID,
    interview_type: InterviewType,
    status: InterviewStatus,
    scheduled_at: datetime,
    duration_minutes: int,
    location_or_link: str | None,
    instructions: str | None,
    google_sync_status: GoogleSyncStatus,
    google_event_id: str | None = None,
    google_meet_link: str | None = None,
    google_sync_error: str | None = None,
    cancellation_reason: str | None = None,
    interviewers: list[OrganisationMember],
    feedback_by_member: dict[uuid.UUID, tuple[int, InterviewRecommendation, str, str, str]]
    | None = None,
) -> Interview:
    existing = db.scalar(
        select(Interview).where(
            Interview.application_id == application.id,
            Interview.interview_type == interview_type,
            Interview.status == status,
        )
    )
    if existing is not None:
        return existing

    interview = Interview(
        application_id=application.id,
        scheduled_by_user_id=scheduled_by_user_id,
        interview_type=interview_type,
        status=status,
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        location_or_link=location_or_link,
        instructions=instructions,
        cancellation_reason=cancellation_reason,
        google_event_id=google_event_id,
        google_meet_link=google_meet_link,
        google_sync_status=google_sync_status,
        google_sync_error=google_sync_error,
    )
    db.add(interview)
    db.flush()

    for member in interviewers:
        assignment = InterviewInterviewer(interview_id=interview.id, member_id=member.id)
        db.add(assignment)
        db.flush()
        if feedback_by_member and member.id in feedback_by_member:
            rating, rec, strengths, concerns, comments = feedback_by_member[member.id]
            db.add(
                InterviewFeedback(
                    interview_interviewer_id=assignment.id,
                    rating=rating,
                    recommendation=rec,
                    strengths=strengths,
                    concerns=concerns,
                    comments=comments,
                )
            )
    db.flush()
    return interview


def _ensure_notification(
    db: Session,
    *,
    user_id: uuid.UUID,
    event_type: str,
    title: str,
    body: str,
    payload: dict[str, Any] | None = None,
    is_read: bool = False,
) -> None:
    existing = db.scalar(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.event_type == event_type,
            Notification.title == title,
        )
    )
    if existing is not None:
        return
    db.add(
        Notification(
            user_id=user_id,
            event_type=event_type,
            title=title,
            body=body,
            payload=payload,
            read_at=utcnow() - timedelta(hours=4) if is_read else None,
        )
    )
    db.flush()


def _ensure_audit_log(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID,
    user_id: uuid.UUID | None,
    organisation_id: uuid.UUID | None,
    details: dict[str, Any] | None = None,
    ip_address: str = "198.51.100.42",
    created_at: datetime | None = None,
) -> None:
    rid = str(resource_id)
    existing = db.scalar(
        select(AuditLog).where(
            AuditLog.action == action,
            AuditLog.resource_type == resource_type,
            AuditLog.resource_id == rid,
        )
    )
    if existing is not None:
        return
    db.add(
        AuditLog(
            action=action,
            resource_type=resource_type,
            resource_id=rid,
            user_id=user_id,
            organisation_id=organisation_id,
            details=details,
            ip_address=ip_address,
            created_at=created_at or utcnow(),
        )
    )
    db.flush()


def seed() -> None:
    settings = get_settings()
    if settings.environment == "prod" and os.environ.get("ALLOW_PROD_SEED") != "1":
        raise RuntimeError("Refusing to seed demo data in production (set ALLOW_PROD_SEED=1).")

    load_all_models()
    now = utcnow()

    with SessionLocal() as db:
        # 1. Users
        platform_admin = _get_or_create_user(
            db, email="admin@seekr.demo", full_name="Platform Admin", is_platform_admin=True
        )
        acme_owner = _get_or_create_user(
            db, email="owner@acmelabs.demo", full_name="Maya Owner", phone="+447700900001"
        )
        acme_admin = _get_or_create_user(
            db, email="admin@acmelabs.demo", full_name="Elena Admin", phone="+447700900004"
        )
        acme_recruiter = _get_or_create_user(
            db, email="recruiter@acmelabs.demo", full_name="Liam Recruiter", phone="+447700900002"
        )
        interviewer_noah = _get_or_create_user(
            db,
            email="interviewer@acmelabs.demo",
            full_name="Noah Interviewer",
            phone="+447700900003",
        )
        interviewer_zara = _get_or_create_user(
            db, email="interviewer2@acmelabs.demo", full_name="Zara Chen", phone="+447700900005"
        )
        orbit_owner = _get_or_create_user(
            db, email="owner@orbitfintech.demo", full_name="Marcus Reid", phone="+447700900010"
        )
        legacy_owner = _get_or_create_user(
            db, email="owner@legacystaffing.demo", full_name="Sandra Cole", phone="+447700900011"
        )
        solo_recruiter = _get_or_create_user(
            db, email="solo@recruiter.demo", full_name="Priya Independent", phone="+447700900012"
        )

        # 2. Organisations (verified, pending, suspended, personal)
        acme = _get_or_create_org(
            db,
            name="Acme Labs",
            slug="acme-labs-demo",
            status=OrganisationStatus.VERIFIED,
            industry="Software",
            location="London, UK",
            website="https://acmelabs.demo",
            description="Demo verified product engineering organisation using Seekr RMS.",
            verified_at=now - timedelta(days=30),
        )
        orbit = _get_or_create_org(
            db,
            name="Orbit Fintech",
            slug="orbit-fintech-demo",
            status=OrganisationStatus.PENDING,
            industry="Financial Technology",
            location="Dublin, IE",
            website="https://orbitfintech.demo",
            description="Fast-growing payments startup awaiting platform verification.",
        )
        legacy = _get_or_create_org(
            db,
            name="Legacy Staffing",
            slug="legacy-staffing-demo",
            status=OrganisationStatus.SUSPENDED,
            industry="Staffing & Recruiting",
            location="Manchester, UK",
            description="Suspended agency showcasing org suspension banner and paused jobs.",
            suspended_at=now - timedelta(days=3),
            suspension_reason="Pending compliance review of candidate outreach practices.",
        )
        solo_org = _get_or_create_org(
            db,
            name="Priya Independent",
            slug="priya-independent-demo",
            status=OrganisationStatus.VERIFIED,
            is_personal=True,
            industry="Talent Consulting",
            location="Remote",
            description="Independent recruiter personal workspace (invitations disabled).",
            verified_at=now - timedelta(days=20),
        )

        # 3. Memberships
        _ensure_member(db, acme.id, acme_owner.id, OrganisationRole.OWNER)
        _ensure_member(db, acme.id, acme_admin.id, OrganisationRole.ADMIN)
        _ensure_member(db, acme.id, acme_recruiter.id, OrganisationRole.RECRUITER)
        noah_member = _ensure_member(db, acme.id, interviewer_noah.id, OrganisationRole.INTERVIEWER)
        zara_member = _ensure_member(db, acme.id, interviewer_zara.id, OrganisationRole.INTERVIEWER)
        _ensure_member(db, orbit.id, orbit_owner.id, OrganisationRole.OWNER)
        _ensure_member(db, legacy.id, legacy_owner.id, OrganisationRole.OWNER)
        _ensure_member(db, solo_org.id, solo_recruiter.id, OrganisationRole.OWNER)

        # 4. Invitations (pending, accepted, revoked, expired)
        _ensure_invitation(
            db,
            org_id=acme.id,
            email="futurehire@acmelabs.demo",
            role=OrganisationRole.RECRUITER,
            status=InvitationStatus.PENDING,
            invited_by_user_id=acme_owner.id,
            expires_at=now + timedelta(days=6),
        )
        _ensure_invitation(
            db,
            org_id=acme.id,
            email="recruiter@acmelabs.demo",
            role=OrganisationRole.RECRUITER,
            status=InvitationStatus.ACCEPTED,
            invited_by_user_id=acme_owner.id,
            expires_at=now + timedelta(days=2),
            accepted_at=now - timedelta(days=14),
        )
        _ensure_invitation(
            db,
            org_id=acme.id,
            email="oldinvite@acmelabs.demo",
            role=OrganisationRole.INTERVIEWER,
            status=InvitationStatus.REVOKED,
            invited_by_user_id=acme_admin.id,
            expires_at=now + timedelta(days=3),
        )
        _ensure_invitation(
            db,
            org_id=acme.id,
            email="lateinvite@acmelabs.demo",
            role=OrganisationRole.INTERVIEWER,
            status=InvitationStatus.EXPIRED,
            invited_by_user_id=acme_owner.id,
            expires_at=now - timedelta(days=2),
        )

        # 5. Normalized skills
        skill_names = (
            "Python",
            "FastAPI",
            "PostgreSQL",
            "Docker",
            "Redis",
            "TypeScript",
            "React",
            "Next.js",
            "Tailwind CSS",
            "SQLAlchemy",
            "AWS",
            "Kubernetes",
            "Product Strategy",
            "Figma",
        )
        skills = {name: _get_or_create_skill(db, name) for name in skill_names}

        # 6. Jobs (all JobStatus & EmploymentType variants)
        backend_criteria = {
            "min_years_experience": 3,
            "required_education": "BSc in Computer Science or equivalent experience",
            "focus_areas": ["FastAPI", "PostgreSQL", "Async queues"],
            "custom_instructions": "Prioritize production API design and testing discipline.",
        }
        job_backend = _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_owner.id,
            title="Senior Python Backend Engineer",
            description="Design and build scalable FastAPI services, ATS workflows, and Celery workers.",
            responsibilities="Own API architecture, schema migrations, observability, and code reviews.",
            qualifications="3+ years with Python, SQLAlchemy, relational databases, and REST APIs.",
            experience_level="Senior",
            employment_type=EmploymentType.FULL_TIME,
            salary_min=Decimal("75000"),
            salary_max=Decimal("95000"),
            salary_currency="GBP",
            location="London, UK",
            is_remote=True,
            application_deadline=now + timedelta(days=30),
            status=JobStatus.PUBLISHED,
            published_at=now - timedelta(days=12),
            ai_screening_enabled=True,
            screening_criteria=backend_criteria,
            skills=skills,
            required_skills=["Python", "FastAPI", "PostgreSQL"],
            preferred_skills=["Redis", "Docker", "SQLAlchemy"],
        )
        job_fullstack = _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_recruiter.id,
            title="Fullstack Engineer (Next.js & FastAPI)",
            description="Ship responsive candidate and recruiter dashboards backed by clean REST APIs.",
            responsibilities="Build TypeScript/Next.js interfaces and collaborate on backend contracts.",
            qualifications="2+ years building React/Next.js apps and consuming typed REST APIs.",
            experience_level="Mid-level",
            employment_type=EmploymentType.FULL_TIME,
            salary_min=Decimal("65000"),
            salary_max=Decimal("85000"),
            salary_currency="GBP",
            location="London, UK (Hybrid)",
            is_remote=False,
            application_deadline=now + timedelta(days=25),
            status=JobStatus.PUBLISHED,
            published_at=now - timedelta(days=9),
            ai_screening_enabled=True,
            screening_criteria={
                "min_years_experience": 2,
                "focus_areas": ["Next.js", "TypeScript", "API integration"],
            },
            skills=skills,
            required_skills=["TypeScript", "React", "Next.js"],
            preferred_skills=["Tailwind CSS", "FastAPI"],
        )
        job_devops = _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_admin.id,
            title="DevOps / Cloud Infrastructure Contractor",
            description="Improve CI/CD pipelines, container security, and Kubernetes deployments on AWS.",
            experience_level="Senior",
            employment_type=EmploymentType.CONTRACT,
            salary_min=Decimal("80"),
            salary_max=Decimal("110"),
            salary_currency="USD",
            location="Remote",
            is_remote=True,
            application_deadline=now + timedelta(days=18),
            status=JobStatus.PUBLISHED,
            published_at=now - timedelta(days=7),
            ai_screening_enabled=False,
            skills=skills,
            required_skills=["AWS", "Docker", "Kubernetes"],
            preferred_skills=["Redis", "PostgreSQL"],
        )
        _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_recruiter.id,
            title="Product Design Intern",
            description="Support UI research, wireframing, and component prototyping for our hiring suite.",
            experience_level="Intern",
            employment_type=EmploymentType.INTERNSHIP,
            salary_min=Decimal("22000"),
            salary_max=Decimal("26000"),
            salary_currency="GBP",
            location="London, UK",
            is_remote=False,
            application_deadline=now + timedelta(days=40),
            status=JobStatus.PAUSED,
            published_at=now - timedelta(days=15),
            ai_screening_enabled=False,
            skills=skills,
            required_skills=["Figma"],
            preferred_skills=["Product Strategy"],
        )
        _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_recruiter.id,
            title="Frontend Engineer (TypeScript)",
            description="Build accessible hiring dashboards and candidate portals in React and TypeScript.",
            experience_level="Mid-level",
            employment_type=EmploymentType.FULL_TIME,
            location="Remote",
            is_remote=True,
            status=JobStatus.DRAFT,
            ai_screening_enabled=True,
            skills=skills,
            required_skills=["TypeScript", "React"],
            preferred_skills=["Tailwind CSS"],
        )
        job_data = _get_or_create_job(
            db,
            org_id=acme.id,
            created_by_user_id=acme_owner.id,
            title="Data Platform Engineer",
            description="Built batch analytics and reporting pipelines for multi-tenant metrics.",
            experience_level="Senior",
            employment_type=EmploymentType.FULL_TIME,
            salary_min=Decimal("70000"),
            salary_max=Decimal("90000"),
            salary_currency="GBP",
            location="London, UK",
            is_remote=False,
            status=JobStatus.CLOSED,
            published_at=now - timedelta(days=45),
            closed_at=now - timedelta(days=4),
            ai_screening_enabled=True,
            skills=skills,
            required_skills=["Python", "PostgreSQL"],
            preferred_skills=["AWS"],
        )
        job_solo = _get_or_create_job(
            db,
            org_id=solo_org.id,
            created_by_user_id=solo_recruiter.id,
            title="Freelance Growth Engineer",
            description="Partner with seed-stage startups on onboarding funnels and experimentation.",
            experience_level="Mid-level",
            employment_type=EmploymentType.FREELANCE,
            salary_min=Decimal("60"),
            salary_max=Decimal("90"),
            salary_currency="USD",
            location="Remote",
            is_remote=True,
            application_deadline=now + timedelta(days=21),
            status=JobStatus.PUBLISHED,
            published_at=now - timedelta(days=5),
            ai_screening_enabled=True,
            skills=skills,
            required_skills=["TypeScript", "Next.js"],
            preferred_skills=["Product Strategy"],
        )
        _get_or_create_job(
            db,
            org_id=orbit.id,
            created_by_user_id=orbit_owner.id,
            title="Payments Backend Engineer",
            description="Design idempotent payment ledger APIs once Orbit Fintech is verified.",
            experience_level="Senior",
            employment_type=EmploymentType.FULL_TIME,
            location="Dublin, IE",
            is_remote=True,
            status=JobStatus.DRAFT,
            ai_screening_enabled=True,
            skills=skills,
            required_skills=["Python", "PostgreSQL"],
            preferred_skills=["Redis"],
        )
        _get_or_create_job(
            db,
            org_id=legacy.id,
            created_by_user_id=legacy_owner.id,
            title="Temporary Office Coordinator",
            description="Paused automatically while Legacy Staffing is under review.",
            experience_level="Entry",
            employment_type=EmploymentType.TEMPORARY,
            location="Manchester, UK",
            is_remote=False,
            status=JobStatus.PAUSED,
            published_at=now - timedelta(days=10),
            ai_screening_enabled=False,
            skills=skills,
            required_skills=["Product Strategy"],
        )

        # 7. Applicants (6 full profiles with career history, skills, CVs)
        ada_u, ada_p, ada_cv = _ensure_applicant_bundle(
            db,
            email="ada@applicant.demo",
            full_name="Ada Lovelace",
            phone="+447700900099",
            headline="Senior Backend Engineer | Python & FastAPI",
            summary="5+ years building reliable distributed backends, APIs, and Celery pipelines.",
            location="London, UK",
            years_of_experience=5,
            linkedin_url="https://linkedin.com/in/ada-lovelace-demo",
            portfolio_url="https://ada.demo",
            skills=skills,
            skill_pairs=[
                ("Python", "expert"),
                ("FastAPI", "advanced"),
                ("PostgreSQL", "advanced"),
                ("Redis", "intermediate"),
            ],
            education=(
                "University of London",
                "BSc",
                "Computer Science",
                date(2016, 9, 1),
                date(2019, 6, 30),
            ),
            work=(
                "Analytical Engines Ltd",
                "Backend Engineer",
                "London, UK",
                date(2021, 1, 1),
                None,
                True,
                "Led FastAPI migration and async Celery screening pipeline.",
            ),
            certification=(
                "AWS Certified Solutions Architect",
                "Amazon Web Services",
                date(2023, 4, 15),
            ),
            resume_title="Ada Lovelace — Backend CV (v2)",
            resume_filename="ada_lovelace_cv_v2.pdf",
            resume_text="Ada Lovelace — Senior Python Backend Engineer with 5 years in FastAPI, PostgreSQL, Redis, Docker, and Celery.",
            extra_deleted_resume=("Ada Lovelace — Old CV (v1)", "ada_lovelace_cv_v1.pdf"),
        )
        kwame_u, kwame_p, kwame_cv = _ensure_applicant_bundle(
            db,
            email="kwame@applicant.demo",
            full_name="Kwame Mensah",
            phone="+447700900101",
            headline="Staff Python & AWS Engineer",
            summary="7 years scaling fintech APIs with FastAPI, SQLAlchemy, PostgreSQL, and AWS.",
            location="Bristol, UK",
            years_of_experience=7,
            linkedin_url="https://linkedin.com/in/kwame-mensah-demo",
            portfolio_url="https://kwame.demo",
            skills=skills,
            skill_pairs=[
                ("Python", "expert"),
                ("FastAPI", "expert"),
                ("SQLAlchemy", "expert"),
                ("AWS", "advanced"),
            ],
            education=(
                "Imperial College London",
                "MEng",
                "Computing",
                date(2014, 10, 1),
                date(2018, 6, 30),
            ),
            work=(
                "PayPulse UK",
                "Senior Backend Engineer",
                "Bristol, UK",
                date(2020, 3, 1),
                None,
                True,
                "Architected high-throughput payment reconciliation services.",
            ),
            certification=(
                "AWS Certified Developer – Associate",
                "Amazon Web Services",
                date(2022, 11, 10),
            ),
            resume_title="Kwame Mensah — Staff Backend CV",
            resume_filename="kwame_mensah_cv.pdf",
            resume_text="Kwame Mensah — 7 years building Python, FastAPI, PostgreSQL, Redis, and AWS microservices.",
        )
        sofia_u, sofia_p, sofia_cv = _ensure_applicant_bundle(
            db,
            email="sofia@applicant.demo",
            full_name="Sofia Patel",
            phone="+447700900102",
            headline="Fullstack Engineer | Next.js, TypeScript & FastAPI",
            summary="Product-minded fullstack developer shipping accessible web apps end-to-end.",
            location="London, UK",
            years_of_experience=4,
            linkedin_url="https://linkedin.com/in/sofia-patel-demo",
            portfolio_url="https://sofiapatel.demo",
            skills=skills,
            skill_pairs=[
                ("TypeScript", "expert"),
                ("React", "expert"),
                ("Next.js", "advanced"),
                ("Tailwind CSS", "advanced"),
                ("FastAPI", "intermediate"),
            ],
            education=(
                "University of Warwick",
                "BSc",
                "Computer Science",
                date(2017, 9, 1),
                date(2020, 6, 30),
            ),
            work=(
                "BrightGrid Software",
                "Fullstack Developer",
                "London, UK",
                date(2021, 7, 1),
                None,
                True,
                "Owned customer analytics UI in Next.js and REST integrations.",
            ),
            certification=None,
            resume_title="Sofia Patel — Fullstack CV",
            resume_filename="sofia_patel_cv.pdf",
            resume_text="Sofia Patel — Fullstack Engineer specializing in TypeScript, React, Next.js, Tailwind CSS, and FastAPI.",
        )
        david_u, david_p, david_cv = _ensure_applicant_bundle(
            db,
            email="david@applicant.demo",
            full_name="David Okafor",
            phone="+447700900103",
            headline="Backend Developer | Python & PostgreSQL",
            summary="3 years building internal tooling and APIs; deepening async systems expertise.",
            location="Birmingham, UK",
            years_of_experience=3,
            linkedin_url="https://linkedin.com/in/david-okafor-demo",
            portfolio_url=None,
            skills=skills,
            skill_pairs=[
                ("Python", "advanced"),
                ("PostgreSQL", "intermediate"),
                ("Docker", "intermediate"),
            ],
            education=(
                "University of Birmingham",
                "BSc",
                "Software Engineering",
                date(2018, 9, 1),
                date(2021, 6, 30),
            ),
            work=(
                "Midlands Logistics",
                "Python Developer",
                "Birmingham, UK",
                date(2021, 9, 1),
                None,
                True,
                "Maintained Django & FastAPI inventory services.",
            ),
            certification=None,
            resume_title="David Okafor — Python CV",
            resume_filename="david_okafor_cv.pdf",
            resume_text="David Okafor — Python & PostgreSQL backend developer with 3 years experience and Docker basics.",
        )
        mei_u, mei_p, mei_cv = _ensure_applicant_bundle(
            db,
            email="mei@applicant.demo",
            full_name="Mei Lin",
            phone="+447700900104",
            headline="Cloud & DevOps Engineer | AWS, Kubernetes, Docker",
            summary="6 years automating zero-downtime deployments and multi-region infrastructure.",
            location="Remote",
            years_of_experience=6,
            linkedin_url="https://linkedin.com/in/mei-lin-demo",
            portfolio_url="https://meilin.demo",
            skills=skills,
            skill_pairs=[
                ("AWS", "expert"),
                ("Kubernetes", "expert"),
                ("Docker", "expert"),
                ("Redis", "intermediate"),
            ],
            education=(
                "University of Edinburgh",
                "MSc",
                "Distributed Systems",
                date(2017, 9, 1),
                date(2018, 9, 1),
            ),
            work=(
                "CloudForge",
                "Senior DevOps Consultant",
                "Remote",
                date(2020, 1, 1),
                None,
                True,
                "Designed EKS clusters, Terraform modules, and GitHub Actions CI.",
            ),
            certification=("Certified Kubernetes Administrator", "CNCF", date(2023, 8, 1)),
            resume_title="Mei Lin — DevOps CV",
            resume_filename="mei_lin_cv.pdf",
            resume_text="Mei Lin — Senior DevOps Engineer experienced with AWS, Kubernetes, Docker, Terraform, and CI/CD.",
        )
        tom_u, tom_p, tom_cv = _ensure_applicant_bundle(
            db,
            email="tom@applicant.demo",
            full_name="Tom Brooks",
            phone="+447700900105",
            headline="Junior Developer transitioning to Backend",
            summary="Self-taught Python builder with strong communication and curiosity.",
            location="Leeds, UK",
            years_of_experience=1,
            linkedin_url="https://linkedin.com/in/tom-brooks-demo",
            portfolio_url="https://tombrooks.demo",
            skills=skills,
            skill_pairs=[("Python", "intermediate"), ("React", "beginner")],
            education=(
                "University of Leeds",
                "BA",
                "Economics",
                date(2018, 9, 1),
                date(2021, 6, 30),
            ),
            work=(
                "NorthTech Support",
                "Technical Support Specialist",
                "Leeds, UK",
                date(2022, 2, 1),
                None,
                True,
                "Automated reporting scripts in Python.",
            ),
            certification=None,
            resume_title="Tom Brooks — Junior CV",
            resume_filename="tom_brooks_cv.pdf",
            resume_text="Tom Brooks — Junior developer with 1 year of Python automation scripts and technical support.",
        )

        # 8. Applications covering ALL 11 ApplicationStatus values under Acme Labs
        # 1) shortlisted — Ada on Senior Backend (with completed strong_match AI eval)
        app_ada_backend = _ensure_application(
            db,
            job=job_backend,
            profile=ada_p,
            applicant_user_id=ada_u.id,
            resume=ada_cv,
            status=ApplicationStatus.SHORTLISTED,
            ai_consent=True,
            cover_letter="Excited to architect reliable FastAPI and Celery systems at Acme Labs.",
            submitted_at=now - timedelta(days=6),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, ada_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
                (
                    ApplicationStatus.SCREENING_PENDING,
                    ApplicationStatus.SCREENING_IN_PROGRESS,
                    None,
                    "AI CV screening in progress",
                ),
                (
                    ApplicationStatus.SCREENING_IN_PROGRESS,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI CV screening completed",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.SHORTLISTED,
                    acme_recruiter.id,
                    "Strong FastAPI and Celery background",
                ),
            ],
        )
        # 2) interview_scheduled — Kwame on Senior Backend (with synced Meet interview)
        app_kwame_backend = _ensure_application(
            db,
            job=job_backend,
            profile=kwame_p,
            applicant_user_id=kwame_u.id,
            resume=kwame_cv,
            status=ApplicationStatus.INTERVIEW_SCHEDULED,
            ai_consent=True,
            cover_letter="7 years scaling fintech Python backends — would love to contribute.",
            submitted_at=now - timedelta(days=8),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, kwame_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
                (
                    ApplicationStatus.SCREENING_PENDING,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI CV screening completed",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.SHORTLISTED,
                    acme_owner.id,
                    "Excellent distributed systems experience",
                ),
                (
                    ApplicationStatus.SHORTLISTED,
                    ApplicationStatus.INTERVIEW_SCHEDULED,
                    acme_recruiter.id,
                    "Technical video interview scheduled",
                ),
            ],
        )
        # 3) interview_completed — Sofia on Fullstack (with completed interview + 2 feedbacks)
        app_sofia_fullstack = _ensure_application(
            db,
            job=job_fullstack,
            profile=sofia_p,
            applicant_user_id=sofia_u.id,
            resume=sofia_cv,
            status=ApplicationStatus.INTERVIEW_COMPLETED,
            ai_consent=True,
            cover_letter="Combining Next.js UX craftsmanship with FastAPI APIs is my sweet spot.",
            submitted_at=now - timedelta(days=10),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, sofia_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI CV screening completed",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.SHORTLISTED,
                    acme_recruiter.id,
                    "Great portfolio and React depth",
                ),
                (
                    ApplicationStatus.SHORTLISTED,
                    ApplicationStatus.INTERVIEW_SCHEDULED,
                    acme_recruiter.id,
                    "Panel interview scheduled",
                ),
                (
                    ApplicationStatus.INTERVIEW_SCHEDULED,
                    ApplicationStatus.INTERVIEW_COMPLETED,
                    acme_recruiter.id,
                    "Panel interview completed",
                ),
            ],
        )
        # 4) awaiting_recruiter_review — David on Senior Backend (partial_match WITH recruiter override)
        app_david_backend = _ensure_application(
            db,
            job=job_backend,
            profile=david_p,
            applicant_user_id=david_u.id,
            resume=david_cv,
            status=ApplicationStatus.AWAITING_RECRUITER_REVIEW,
            ai_consent=True,
            cover_letter="Ready to step up into a senior backend role with a great team.",
            submitted_at=now - timedelta(days=4),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, david_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
                (
                    ApplicationStatus.SCREENING_PENDING,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI CV screening completed",
                ),
            ],
        )
        # 5) screening_pending — Mei on Fullstack (queued eval)
        app_mei_fullstack = _ensure_application(
            db,
            job=job_fullstack,
            profile=mei_p,
            applicant_user_id=mei_u.id,
            resume=mei_cv,
            status=ApplicationStatus.SCREENING_PENDING,
            ai_consent=True,
            cover_letter="Interested in bridging platform reliability and frontend developer experience.",
            submitted_at=now - timedelta(hours=10),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, mei_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
            ],
        )
        # 6) screening_in_progress — Kwame on Fullstack
        app_kwame_fullstack = _ensure_application(
            db,
            job=job_fullstack,
            profile=kwame_p,
            applicant_user_id=kwame_u.id,
            resume=kwame_cv,
            status=ApplicationStatus.SCREENING_IN_PROGRESS,
            ai_consent=True,
            cover_letter="Open to fullstack ownership across Python and TypeScript.",
            submitted_at=now - timedelta(hours=6),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, kwame_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
                (
                    ApplicationStatus.SCREENING_PENDING,
                    ApplicationStatus.SCREENING_IN_PROGRESS,
                    None,
                    "AI CV screening in progress",
                ),
            ],
        )
        # 7) submitted — Tom on DevOps (raw submitted stage)
        _ensure_application(
            db,
            job=job_devops,
            profile=tom_p,
            applicant_user_id=tom_u.id,
            resume=tom_cv,
            status=ApplicationStatus.SUBMITTED,
            ai_consent=False,
            cover_letter="Eager to learn cloud infrastructure and support your engineering team.",
            submitted_at=now - timedelta(hours=2),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, tom_u.id, "Application submitted"),
            ],
        )
        # 8) interview_pending — Ada on Fullstack (cancelled phone screen reverted to interview_pending)
        app_ada_fullstack = _ensure_application(
            db,
            job=job_fullstack,
            profile=ada_p,
            applicant_user_id=ada_u.id,
            resume=ada_cv,
            status=ApplicationStatus.INTERVIEW_PENDING,
            ai_consent=True,
            cover_letter="Applying for the fullstack team as well — strong API background.",
            submitted_at=now - timedelta(days=5),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, ada_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SHORTLISTED,
                    acme_recruiter.id,
                    "Strong internal referral",
                ),
                (
                    ApplicationStatus.SHORTLISTED,
                    ApplicationStatus.INTERVIEW_PENDING,
                    acme_recruiter.id,
                    "Phone screen cancelled; awaiting reschedule",
                ),
            ],
        )
        # 9) hired — Mei on DevOps
        _ensure_application(
            db,
            job=job_devops,
            profile=mei_p,
            applicant_user_id=mei_u.id,
            resume=mei_cv,
            status=ApplicationStatus.HIRED,
            ai_consent=False,
            cover_letter="Available immediately for the Kubernetes infrastructure engagement.",
            submitted_at=now - timedelta(days=18),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, mei_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI screening disabled for this job",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.SHORTLISTED,
                    acme_admin.id,
                    "Strong EKS experience",
                ),
                (
                    ApplicationStatus.SHORTLISTED,
                    ApplicationStatus.HIRED,
                    acme_owner.id,
                    "Offer accepted",
                ),
            ],
        )
        # 10) rejected — Tom on Senior Backend (with weak_match AI evaluation)
        app_tom_backend = _ensure_application(
            db,
            job=job_backend,
            profile=tom_p,
            applicant_user_id=tom_u.id,
            resume=tom_cv,
            status=ApplicationStatus.REJECTED,
            ai_consent=True,
            cover_letter="Would love to grow into backend engineering at Acme.",
            submitted_at=now - timedelta(days=11),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, tom_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SCREENING_PENDING,
                    None,
                    "Queued for AI CV screening",
                ),
                (
                    ApplicationStatus.SCREENING_PENDING,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI CV screening completed",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.REJECTED,
                    acme_recruiter.id,
                    "Looking for 3+ years production backend experience",
                ),
            ],
        )
        # 11) withdrawn — David on Data Platform (closed job)
        _ensure_application(
            db,
            job=job_data,
            profile=david_p,
            applicant_user_id=david_u.id,
            resume=david_cv,
            status=ApplicationStatus.WITHDRAWN,
            ai_consent=False,
            cover_letter="Interested in transitioning toward data engineering.",
            submitted_at=now - timedelta(days=20),
            withdrawn_at=now - timedelta(days=12),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, david_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "Applicant declined AI screening",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.WITHDRAWN,
                    david_u.id,
                    "Accepted another interview process",
                ),
            ],
        )
        # 12) interview_scheduled — Sofia on Senior Backend (failed AI eval + manual interview link)
        app_sofia_backend = _ensure_application(
            db,
            job=job_backend,
            profile=sofia_p,
            applicant_user_id=sofia_u.id,
            resume=sofia_cv,
            status=ApplicationStatus.INTERVIEW_SCHEDULED,
            ai_consent=True,
            cover_letter="Expanding deeper into backend platform work.",
            submitted_at=now - timedelta(days=3),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, sofia_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    None,
                    "AI screening failed; moved to manual review",
                ),
                (
                    ApplicationStatus.AWAITING_RECRUITER_REVIEW,
                    ApplicationStatus.SHORTLISTED,
                    acme_recruiter.id,
                    "Strong engineering fundamentals",
                ),
                (
                    ApplicationStatus.SHORTLISTED,
                    ApplicationStatus.INTERVIEW_SCHEDULED,
                    acme_recruiter.id,
                    "Rescheduled video interview",
                ),
            ],
        )
        # 13) shortlisted — Ada on Priya Independent (tests second org data)
        _ensure_application(
            db,
            job=job_solo,
            profile=ada_p,
            applicant_user_id=ada_u.id,
            resume=ada_cv,
            status=ApplicationStatus.SHORTLISTED,
            ai_consent=False,
            cover_letter="Available for part-time advisory work.",
            submitted_at=now - timedelta(days=2),
            history_steps=[
                (None, ApplicationStatus.SUBMITTED, ada_u.id, "Application submitted"),
                (
                    ApplicationStatus.SUBMITTED,
                    ApplicationStatus.SHORTLISTED,
                    solo_recruiter.id,
                    "Great fit for client startup",
                ),
            ],
        )

        # 9. AI CV Evaluations (all statuses + override)
        _ensure_evaluation(
            db,
            application=app_ada_backend,
            status=EvaluationStatus.COMPLETED,
            overall_score=91.5,
            recommendation="strong_match",
            summary="Exceptional alignment with FastAPI, PostgreSQL, Redis, and Celery requirements with 5 years of production ownership.",
            qualifications_assessment="BSc Computer Science exceeds the stated education requirement.",
            identified_skills=["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Celery"],
            relevant_experience=[
                {
                    "role": "Backend Engineer",
                    "company": "Analytical Engines Ltd",
                    "duration": "2021 - Present",
                    "relevance_note": "Led FastAPI migration and async Celery pipeline.",
                }
            ],
            missing_requirements=[],
            strengths=[
                "5 years production Python & FastAPI experience",
                "Hands-on Celery + Redis async architecture",
                "AWS Solutions Architect certified",
            ],
            skill_gaps=["Limited explicit Kubernetes exposure"],
            criteria_snapshot=backend_criteria,
            completed_at=now - timedelta(days=5),
        )
        _ensure_evaluation(
            db,
            application=app_kwame_backend,
            status=EvaluationStatus.COMPLETED,
            overall_score=84.0,
            recommendation="good_match",
            summary="Strong fintech backend track record with FastAPI, PostgreSQL, and AWS.",
            qualifications_assessment="MEng Computing from Imperial College London.",
            identified_skills=["Python", "FastAPI", "PostgreSQL", "SQLAlchemy", "AWS", "Redis"],
            relevant_experience=[
                {
                    "role": "Senior Backend Engineer",
                    "company": "PayPulse UK",
                    "duration": "2020 - Present",
                    "relevance_note": "Architected high-throughput payment reconciliation APIs.",
                }
            ],
            missing_requirements=[],
            strengths=["Deep SQLAlchemy & PostgreSQL optimization", "7 years senior ownership"],
            skill_gaps=["No explicit Celery mention in CV"],
            criteria_snapshot=backend_criteria,
            completed_at=now - timedelta(days=7),
        )
        _ensure_evaluation(
            db,
            application=app_david_backend,
            status=EvaluationStatus.COMPLETED,
            overall_score=58.5,
            recommendation="partial_match",
            summary="Meets minimum years with Python/PostgreSQL but lacks explicit Redis and async queue experience.",
            qualifications_assessment="BSc Software Engineering aligns well.",
            identified_skills=["Python", "PostgreSQL", "Docker"],
            missing_requirements=["Production Redis / Celery experience"],
            strengths=["Solid relational database foundation", "Direct FastAPI maintenance work"],
            skill_gaps=["Async task queues", "Observability at scale"],
            criteria_snapshot=backend_criteria,
            completed_at=now - timedelta(days=3),
            override=(
                "strong_match",
                "GitHub portfolio shows strong FastAPI & Redis queue side projects not listed on the CV.",
                acme_recruiter.id,
                now - timedelta(days=2),
            ),
        )
        _ensure_evaluation(
            db,
            application=app_tom_backend,
            status=EvaluationStatus.COMPLETED,
            overall_score=34.0,
            recommendation="weak_match",
            summary="Early-career candidate with Python scripting background; below senior requirements.",
            qualifications_assessment="BA Economics — non-CS degree with self-taught scripting.",
            identified_skills=["Python"],
            missing_requirements=["3+ years backend API experience", "FastAPI", "PostgreSQL"],
            strengths=["Strong communication and automation initiative"],
            skill_gaps=["REST API design", "PostgreSQL", "Production testing"],
            criteria_snapshot=backend_criteria,
            completed_at=now - timedelta(days=10),
        )
        _ensure_evaluation(
            db,
            application=app_sofia_backend,
            status=EvaluationStatus.FAILED,
            attempt_count=3,
            failure_reason="Transient Gemini API timeout after 3 retries. Manual review available.",
            criteria_snapshot=backend_criteria,
        )
        _ensure_evaluation(
            db,
            application=app_kwame_fullstack,
            status=EvaluationStatus.IN_PROGRESS,
            attempt_count=1,
            criteria_snapshot={"min_years_experience": 2, "focus_areas": ["Next.js", "TypeScript"]},
        )
        _ensure_evaluation(
            db,
            application=app_mei_fullstack,
            status=EvaluationStatus.PENDING,
            attempt_count=0,
            criteria_snapshot={"min_years_experience": 2, "focus_areas": ["Next.js", "TypeScript"]},
        )

        # 10. Interviews (all types, statuses, Google sync states + immutable feedback)
        _ensure_interview(
            db,
            application=app_kwame_backend,
            scheduled_by_user_id=acme_recruiter.id,
            interview_type=InterviewType.VIDEO,
            status=InterviewStatus.SCHEDULED,
            scheduled_at=now + timedelta(days=3, hours=2),
            duration_minutes=60,
            location_or_link="https://meet.google.com/abc-defg-hij",
            instructions="Please prepare a walkthrough of a distributed backend service you architected.",
            google_sync_status=GoogleSyncStatus.SYNCED,
            google_event_id="evt_demo_kwame_001",
            google_meet_link="https://meet.google.com/abc-defg-hij",
            interviewers=[noah_member, zara_member],
        )
        _ensure_interview(
            db,
            application=app_sofia_backend,
            scheduled_by_user_id=acme_recruiter.id,
            interview_type=InterviewType.VIDEO,
            status=InterviewStatus.RESCHEDULED,
            scheduled_at=now + timedelta(days=5, hours=1),
            duration_minutes=45,
            location_or_link="https://meet.google.com/xyz-uvwx-rst",
            instructions="Moved by 1 hour per candidate request. Focus on API error handling and testing.",
            google_sync_status=GoogleSyncStatus.MANUAL,
            interviewers=[noah_member],
        )
        _ensure_interview(
            db,
            application=app_ada_backend,
            scheduled_by_user_id=acme_owner.id,
            interview_type=InterviewType.PHYSICAL,
            status=InterviewStatus.SCHEDULED,
            scheduled_at=now + timedelta(days=7, hours=3),
            duration_minutes=90,
            location_or_link="Acme Labs HQ, 42 Clerkenwell Rd, London EC1M 5PS (Room 3B)",
            instructions="Bring photo ID for building reception. Whiteboard system design session.",
            google_sync_status=GoogleSyncStatus.NOT_APPLICABLE,
            interviewers=[zara_member],
        )
        _ensure_interview(
            db,
            application=app_sofia_fullstack,
            scheduled_by_user_id=acme_recruiter.id,
            interview_type=InterviewType.VIDEO,
            status=InterviewStatus.COMPLETED,
            scheduled_at=now - timedelta(days=2),
            duration_minutes=60,
            location_or_link="https://meet.google.com/old-meet-lnk",
            instructions="Fullstack pairing session in Next.js + FastAPI.",
            google_sync_status=GoogleSyncStatus.FAILED,
            google_sync_error="Google Calendar token expired; manual link was shared instead.",
            interviewers=[noah_member, zara_member],
            feedback_by_member={
                noah_member.id: (
                    5,
                    InterviewRecommendation.STRONG_YES,
                    "Clean component architecture and very sharp API contract instincts.",
                    "None notable.",
                    "Strong hire recommendation for the fullstack squad.",
                ),
                zara_member.id: (
                    4,
                    InterviewRecommendation.YES,
                    "Great communication and pragmatic tradeoffs under time pressure.",
                    "Could go deeper on database indexing.",
                    "Solid yes — pairs well with our senior backend engineers.",
                ),
            },
        )
        _ensure_interview(
            db,
            application=app_ada_fullstack,
            scheduled_by_user_id=acme_recruiter.id,
            interview_type=InterviewType.TELEPHONE,
            status=InterviewStatus.CANCELLED,
            scheduled_at=now + timedelta(days=1),
            duration_minutes=30,
            location_or_link="+44 20 7946 0192",
            instructions="Introductory recruiter phone screen.",
            cancellation_reason="Prioritizing the Senior Python Backend loop first.",
            google_sync_status=GoogleSyncStatus.NOT_APPLICABLE,
            interviewers=[noah_member],
        )

        # 11. Notifications (mix of read & unread across roles)
        _ensure_notification(
            db,
            user_id=acme_owner.id,
            event_type="organisation_verified",
            title="Organisation verified: Acme Labs",
            body="Acme Labs has been verified. You can now publish job vacancies.",
            payload={"organisation_id": str(acme.id)},
            is_read=True,
        )
        _ensure_notification(
            db,
            user_id=acme_owner.id,
            event_type="cv_screening_completed",
            title="AI screening completed: Ada Lovelace",
            body="CV screening for Ada Lovelace (Senior Python Backend Engineer) completed with score 91.5/100 (strong_match).",
            payload={"application_id": str(app_ada_backend.id), "overall_score": 91.5},
            is_read=False,
        )
        _ensure_notification(
            db,
            user_id=acme_owner.id,
            event_type="cv_screening_failed",
            title="AI screening failed: Sofia Patel",
            body="CV screening failed after retries. Manual review is available.",
            payload={"application_id": str(app_sofia_backend.id)},
            is_read=False,
        )
        _ensure_notification(
            db,
            user_id=acme_recruiter.id,
            event_type="new_application_received",
            title="New application: Senior Python Backend Engineer",
            body="David Okafor applied for Senior Python Backend Engineer.",
            payload={"application_id": str(app_david_backend.id), "job_id": str(job_backend.id)},
            is_read=False,
        )
        _ensure_notification(
            db,
            user_id=interviewer_noah.id,
            event_type="interview_scheduled",
            title="Interview scheduled: Senior Python Backend Engineer",
            body="You are assigned to interview Kwame Mensah via video call.",
            payload={"application_id": str(app_kwame_backend.id)},
            is_read=False,
        )
        _ensure_notification(
            db,
            user_id=ada_u.id,
            event_type="application_submitted",
            title="Application submitted: Senior Python Backend Engineer",
            body="Your application for Senior Python Backend Engineer at Acme Labs has been received.",
            payload={"application_id": str(app_ada_backend.id), "job_id": str(job_backend.id)},
            is_read=True,
        )
        _ensure_notification(
            db,
            user_id=ada_u.id,
            event_type="application_shortlisted",
            title="Application shortlisted: Senior Python Backend Engineer",
            body="Your application for Senior Python Backend Engineer at Acme Labs has been shortlisted.",
            payload={"application_id": str(app_ada_backend.id)},
            is_read=False,
        )
        _ensure_notification(
            db,
            user_id=ada_u.id,
            event_type="interview_scheduled",
            title="Interview scheduled: Senior Python Backend Engineer",
            body="Your physical interview at Acme Labs HQ has been scheduled.",
            payload={"application_id": str(app_ada_backend.id)},
            is_read=False,
        )

        # 12. Audit logs (for both org & admin Audit Log tables)
        _ensure_audit_log(
            db,
            action="admin.organisation_verified",
            resource_type="organisation",
            resource_id=acme.id,
            user_id=platform_admin.id,
            organisation_id=acme.id,
            details={"organisation_name": acme.name},
            created_at=now - timedelta(days=30),
        )
        _ensure_audit_log(
            db,
            action="admin.organisation_suspended",
            resource_type="organisation",
            resource_id=legacy.id,
            user_id=platform_admin.id,
            organisation_id=legacy.id,
            details={"reason": legacy.suspension_reason, "paused_jobs_count": 1},
            created_at=now - timedelta(days=3),
        )
        _ensure_audit_log(
            db,
            action="job.published",
            resource_type="job",
            resource_id=job_backend.id,
            user_id=acme_owner.id,
            organisation_id=acme.id,
            details={"title": job_backend.title},
            created_at=now - timedelta(days=12),
        )
        _ensure_audit_log(
            db,
            action="application.shortlisted",
            resource_type="application",
            resource_id=app_ada_backend.id,
            user_id=acme_recruiter.id,
            organisation_id=acme.id,
            details={"from_status": "awaiting_recruiter_review", "to_status": "shortlisted"},
            created_at=now - timedelta(days=4),
        )
        _ensure_audit_log(
            db,
            action="screening.overridden",
            resource_type="cv_evaluation",
            resource_id=app_david_backend.id,
            user_id=acme_recruiter.id,
            organisation_id=acme.id,
            details={"recommendation": "strong_match", "reason": "Strong GitHub portfolio."},
            created_at=now - timedelta(days=2),
        )
        _ensure_audit_log(
            db,
            action="interview.scheduled",
            resource_type="interview",
            resource_id=app_kwame_backend.id,
            user_id=acme_recruiter.id,
            organisation_id=acme.id,
            details={"interview_type": "video", "google_sync_status": "synced"},
            created_at=now - timedelta(days=2),
        )

        demo_accounts = (
            ("Platform Admin", platform_admin.email),
            ("Acme Owner", acme_owner.email),
            ("Acme Admin", acme_admin.email),
            ("Acme Recruiter", acme_recruiter.email),
            ("Acme Interviewer 1", interviewer_noah.email),
            ("Acme Interviewer 2", interviewer_zara.email),
            ("Orbit Owner (pending)", orbit_owner.email),
            ("Legacy Owner (suspended)", legacy_owner.email),
            ("Independent Recruiter", solo_recruiter.email),
            ("Applicant (Ada)", ada_u.email),
            ("Applicant (Kwame)", kwame_u.email),
            ("Applicant (Sofia)", sofia_u.email),
            ("Applicant (David)", david_u.email),
            ("Applicant (Mei)", mei_u.email),
            ("Applicant (Tom)", tom_u.email),
        )
        db.commit()

    print("Rich demo data seeded successfully.")
    print(f"Password for all demo accounts: {DEMO_PASSWORD}")
    for label, email in demo_accounts:
        print(f"  - {label:26s}: {email}")


if __name__ == "__main__":
    seed()
