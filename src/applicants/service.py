import hashlib
import io
import re
import uuid
import zipfile
from pathlib import PurePosixPath

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from accounts.models import User
from applicants.models import (
    ApplicantProfile,
    ApplicantSkill,
    Certification,
    Education,
    Resume,
    WorkExperience,
)
from applicants.schemas import (
    ApplicantProfileResponse,
    ApplicantProfileUpdateRequest,
    ApplicantSkillInput,
    ApplicantSkillResponse,
    CertificationCreateRequest,
    CertificationUpdateRequest,
    EducationCreateRequest,
    EducationUpdateRequest,
    ResumeResponse,
    WorkExperienceCreateRequest,
    WorkExperienceUpdateRequest,
)
from core.config import get_settings
from core.database import utcnow
from core.exceptions import AppException, BadRequestError, ConflictError, NotFoundError
from core.storage import FileStorage
from jobs.models import Skill
from jobs.schemas import SkillResponse

PDF_CONTENT_TYPE = "application/pdf"
DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"


def _normalize_skill(raw: str) -> tuple[str, str]:
    display = " ".join(raw.strip().split())
    return display.lower(), display


def _sanitize_filename(filename: str | None, fallback_ext: str) -> str:
    if not filename:
        return f"resume{fallback_ext}"
    cleaned = PurePosixPath(filename.replace("\\", "/")).name
    cleaned = re.sub(r'[\x00-\x1f\x7f"\\;]+', "", cleaned).strip()
    if not cleaned:
        return f"resume{fallback_ext}"
    return cleaned[:255]


def _validate_resume_file(filename: str | None, data: bytes) -> tuple[str, str, str]:
    """Validate size, extension, and magic bytes. Returns (safe_name, ext, content_type)."""
    settings = get_settings()
    if not data:
        raise BadRequestError("Uploaded CV file is empty.", code="EMPTY_FILE")
    if len(data) > settings.max_resume_size_bytes:
        raise AppException(
            f"CV file exceeds the maximum allowed size of {settings.max_resume_size_mb} MB.",
            code="FILE_TOO_LARGE",
            status_code=413,
        )

    raw_name = filename or ""
    ext = PurePosixPath(raw_name.replace("\\", "/")).suffix.lower()

    if ext == ".pdf":
        if not data.startswith(PDF_MAGIC):
            raise BadRequestError(
                "Invalid PDF file content.",
                code="INVALID_FILE_TYPE",
            )
        return _sanitize_filename(raw_name, ".pdf"), ".pdf", PDF_CONTENT_TYPE

    if ext == ".docx":
        if not data.startswith(ZIP_MAGIC) or not _is_valid_docx_archive(data):
            raise BadRequestError(
                "Invalid DOCX file content.",
                code="INVALID_FILE_TYPE",
            )
        return _sanitize_filename(raw_name, ".docx"), ".docx", DOCX_CONTENT_TYPE

    raise BadRequestError(
        "Unsupported CV file type. Only PDF and DOCX files are allowed.",
        code="INVALID_FILE_TYPE",
    )


def _is_valid_docx_archive(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return False
    return "[Content_Types].xml" in names and any(name.startswith("word/") for name in names)


def to_resume_response(resume: Resume) -> ResumeResponse:
    return ResumeResponse(
        id=resume.id,
        title=resume.title,
        original_filename=resume.original_filename,
        content_type=resume.content_type,
        file_size_bytes=resume.file_size_bytes,
        checksum_sha256=resume.checksum_sha256,
        version=resume.version,
        is_deleted=resume.deleted_at is not None,
        created_at=resume.created_at,
        updated_at=resume.updated_at,
    )


def to_skill_responses(profile: ApplicantProfile) -> list[ApplicantSkillResponse]:
    items = [
        ApplicantSkillResponse(
            skill=SkillResponse.model_validate(link.skill),
            proficiency=link.proficiency,
        )
        for link in profile.applicant_skills
    ]
    items.sort(key=lambda item: item.skill.name)
    return items


def create_applicant_profile(db: Session, user: User) -> ApplicantProfileResponse:
    existing = db.scalar(select(ApplicantProfile.id).where(ApplicantProfile.user_id == user.id))
    if existing is not None:
        raise ConflictError(
            "An applicant profile already exists for this account.",
            code="APPLICANT_PROFILE_EXISTS",
        )
    profile = ApplicantProfile(user_id=user.id)
    db.add(profile)
    db.commit()
    return get_full_profile(db, profile.id)


def get_full_profile(
    db: Session,
    profile_id: uuid.UUID,
    *,
    include_deleted_resumes: bool = False,
) -> ApplicantProfileResponse:
    profile = db.scalar(
        select(ApplicantProfile)
        .where(ApplicantProfile.id == profile_id)
        .options(
            selectinload(ApplicantProfile.education),
            selectinload(ApplicantProfile.work_experiences),
            selectinload(ApplicantProfile.certifications),
            selectinload(ApplicantProfile.applicant_skills).selectinload(ApplicantSkill.skill),
            selectinload(ApplicantProfile.resumes),
        )
    )
    if profile is None:
        raise NotFoundError("Applicant profile not found.", code="APPLICANT_PROFILE_NOT_FOUND")

    resumes = [
        to_resume_response(r)
        for r in sorted(profile.resumes, key=lambda item: item.version, reverse=True)
        if include_deleted_resumes or r.deleted_at is None
    ]
    return ApplicantProfileResponse(
        id=profile.id,
        user_id=profile.user_id,
        headline=profile.headline,
        summary=profile.summary,
        location=profile.location,
        linkedin_url=profile.linkedin_url,
        portfolio_url=profile.portfolio_url,
        years_of_experience=profile.years_of_experience,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
        education=list(profile.education),
        work_experiences=list(profile.work_experiences),
        certifications=list(profile.certifications),
        skills=to_skill_responses(profile),
        resumes=resumes,
    )


def update_profile(
    db: Session,
    profile: ApplicantProfile,
    payload: ApplicantProfileUpdateRequest,
) -> ApplicantProfile:
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return profile


# --- Education ---


def list_education(db: Session, profile_id: uuid.UUID) -> list[Education]:
    return list(
        db.scalars(
            select(Education)
            .where(Education.applicant_profile_id == profile_id)
            .order_by(Education.start_date.desc(), Education.created_at.desc())
        ).all()
    )


def add_education(
    db: Session,
    profile_id: uuid.UUID,
    payload: EducationCreateRequest,
) -> Education:
    item = Education(applicant_profile_id=profile_id, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def update_education(
    db: Session,
    profile_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: EducationUpdateRequest,
) -> Education:
    item = db.scalar(
        select(Education).where(
            Education.id == item_id,
            Education.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Education entry not found.", code="EDUCATION_NOT_FOUND")

    updates = payload.model_dump(exclude_unset=True)
    start = updates.get("start_date", item.start_date)
    end = updates.get("end_date", item.end_date)
    if start and end and end < start:
        raise BadRequestError("end_date cannot be earlier than start_date.", code="INVALID_DATES")

    for field, value in updates.items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


def delete_education(db: Session, profile_id: uuid.UUID, item_id: uuid.UUID) -> None:
    item = db.scalar(
        select(Education).where(
            Education.id == item_id,
            Education.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Education entry not found.", code="EDUCATION_NOT_FOUND")
    db.delete(item)
    db.commit()


# --- Work experiences ---


def list_work_experiences(db: Session, profile_id: uuid.UUID) -> list[WorkExperience]:
    return list(
        db.scalars(
            select(WorkExperience)
            .where(WorkExperience.applicant_profile_id == profile_id)
            .order_by(WorkExperience.start_date.desc(), WorkExperience.created_at.desc())
        ).all()
    )


def add_work_experience(
    db: Session,
    profile_id: uuid.UUID,
    payload: WorkExperienceCreateRequest,
) -> WorkExperience:
    item = WorkExperience(applicant_profile_id=profile_id, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def update_work_experience(
    db: Session,
    profile_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: WorkExperienceUpdateRequest,
) -> WorkExperience:
    item = db.scalar(
        select(WorkExperience).where(
            WorkExperience.id == item_id,
            WorkExperience.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Work experience entry not found.", code="WORK_EXPERIENCE_NOT_FOUND")

    updates = payload.model_dump(exclude_unset=True)
    is_current = updates.get("is_current", item.is_current)
    start = updates.get("start_date", item.start_date)
    end = None if is_current else updates.get("end_date", item.end_date)
    if not is_current and start and end and end < start:
        raise BadRequestError("end_date cannot be earlier than start_date.", code="INVALID_DATES")

    for field, value in updates.items():
        setattr(item, field, value)
    if is_current:
        item.end_date = None
    db.commit()
    db.refresh(item)
    return item


def delete_work_experience(db: Session, profile_id: uuid.UUID, item_id: uuid.UUID) -> None:
    item = db.scalar(
        select(WorkExperience).where(
            WorkExperience.id == item_id,
            WorkExperience.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Work experience entry not found.", code="WORK_EXPERIENCE_NOT_FOUND")
    db.delete(item)
    db.commit()


# --- Certifications ---


def list_certifications(db: Session, profile_id: uuid.UUID) -> list[Certification]:
    return list(
        db.scalars(
            select(Certification)
            .where(Certification.applicant_profile_id == profile_id)
            .order_by(Certification.issue_date.desc(), Certification.created_at.desc())
        ).all()
    )


def add_certification(
    db: Session,
    profile_id: uuid.UUID,
    payload: CertificationCreateRequest,
) -> Certification:
    item = Certification(applicant_profile_id=profile_id, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def update_certification(
    db: Session,
    profile_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: CertificationUpdateRequest,
) -> Certification:
    item = db.scalar(
        select(Certification).where(
            Certification.id == item_id,
            Certification.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Certification not found.", code="CERTIFICATION_NOT_FOUND")

    updates = payload.model_dump(exclude_unset=True)
    issue = updates.get("issue_date", item.issue_date)
    expiry = updates.get("expiry_date", item.expiry_date)
    if issue and expiry and expiry < issue:
        raise BadRequestError(
            "expiry_date cannot be earlier than issue_date.",
            code="INVALID_DATES",
        )

    for field, value in updates.items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


def delete_certification(db: Session, profile_id: uuid.UUID, item_id: uuid.UUID) -> None:
    item = db.scalar(
        select(Certification).where(
            Certification.id == item_id,
            Certification.applicant_profile_id == profile_id,
        )
    )
    if item is None:
        raise NotFoundError("Certification not found.", code="CERTIFICATION_NOT_FOUND")
    db.delete(item)
    db.commit()


# --- Skills ---


def list_applicant_skills(db: Session, profile_id: uuid.UUID) -> list[ApplicantSkillResponse]:
    links = db.scalars(
        select(ApplicantSkill)
        .where(ApplicantSkill.applicant_profile_id == profile_id)
        .options(selectinload(ApplicantSkill.skill))
    ).all()
    items = [
        ApplicantSkillResponse(
            skill=SkillResponse.model_validate(link.skill),
            proficiency=link.proficiency,
        )
        for link in links
    ]
    items.sort(key=lambda item: item.skill.name)
    return items


def replace_applicant_skills(
    db: Session,
    profile_id: uuid.UUID,
    skills: list[ApplicantSkillInput],
) -> list[ApplicantSkillResponse]:
    desired: dict[str, tuple[str, str | None]] = {}
    for entry in skills:
        norm, display = _normalize_skill(entry.name)
        desired[norm] = (display, entry.proficiency)

    db.execute(delete(ApplicantSkill).where(ApplicantSkill.applicant_profile_id == profile_id))
    db.flush()

    if desired:
        existing = {
            skill.name: skill
            for skill in db.scalars(select(Skill).where(Skill.name.in_(list(desired.keys())))).all()
        }
        for norm, (display, proficiency) in desired.items():
            skill = existing.get(norm)
            if skill is None:
                skill = Skill(name=norm, display_name=display)
                db.add(skill)
                db.flush()
                existing[norm] = skill
            db.add(
                ApplicantSkill(
                    applicant_profile_id=profile_id,
                    skill_id=skill.id,
                    proficiency=proficiency,
                )
            )

    db.commit()
    return list_applicant_skills(db, profile_id)


def delete_applicant_skill(db: Session, profile_id: uuid.UUID, skill_id: uuid.UUID) -> None:
    link = db.scalar(
        select(ApplicantSkill).where(
            ApplicantSkill.applicant_profile_id == profile_id,
            ApplicantSkill.skill_id == skill_id,
        )
    )
    if link is None:
        raise NotFoundError("Skill not found on applicant profile.", code="SKILL_NOT_FOUND")
    db.delete(link)
    db.commit()


# --- Resumes (immutable versions, soft delete) ---


def upload_resume(
    db: Session,
    profile_id: uuid.UUID,
    storage: FileStorage,
    *,
    filename: str | None,
    data: bytes,
    title: str | None = None,
) -> ResumeResponse:
    safe_name, ext, content_type = _validate_resume_file(filename, data)
    checksum = hashlib.sha256(data).hexdigest()

    current_max = db.scalar(
        select(func.max(Resume.version)).where(Resume.applicant_profile_id == profile_id)
    )
    next_version = int(current_max or 0) + 1

    resume_id = uuid.uuid4()
    storage_key = f"resumes/{profile_id}/{resume_id}{ext}"
    display_title = title.strip()[:200] if title and title.strip() else safe_name

    asset = storage.save_document(storage_key, data, content_type)
    try:
        resume = Resume(
            id=resume_id,
            applicant_profile_id=profile_id,
            title=display_title,
            original_filename=safe_name,
            storage_key=asset.key,
            content_type=content_type,
            file_size_bytes=len(data),
            checksum_sha256=checksum,
            version=next_version,
        )
        db.add(resume)
        db.commit()
        db.refresh(resume)
    except Exception:
        db.rollback()
        storage.delete(asset.key, resource_type="raw")
        raise

    return to_resume_response(resume)


def list_resumes(db: Session, profile_id: uuid.UUID) -> list[ResumeResponse]:
    resumes = db.scalars(
        select(Resume)
        .where(
            Resume.applicant_profile_id == profile_id,
            Resume.deleted_at.is_(None),
        )
        .order_by(Resume.version.desc())
    ).all()
    return [to_resume_response(r) for r in resumes]


def get_active_resume_or_404(
    db: Session,
    profile_id: uuid.UUID,
    resume_id: uuid.UUID,
) -> Resume:
    resume = db.scalar(
        select(Resume).where(
            Resume.id == resume_id,
            Resume.applicant_profile_id == profile_id,
            Resume.deleted_at.is_(None),
        )
    )
    if resume is None:
        raise NotFoundError("CV not found.", code="RESUME_NOT_FOUND")
    return resume


def read_resume_bytes(storage: FileStorage, resume: Resume) -> bytes:
    try:
        return storage.read(resume.storage_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Stored CV file is missing.", code="RESUME_FILE_NOT_FOUND") from exc


def soft_delete_resume(db: Session, profile_id: uuid.UUID, resume_id: uuid.UUID) -> None:
    resume = get_active_resume_or_404(db, profile_id, resume_id)
    resume.deleted_at = utcnow()
    db.commit()
