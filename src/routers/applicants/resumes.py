import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from sqlalchemy.orm import Session

from accounts.dependencies import require_applicant
from applicants import service
from applicants.models import ApplicantProfile, Resume
from applicants.schemas import ResumeResponse
from core.dependencies import get_db, get_storage
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse
from core.storage import FileStorage

router = APIRouter(
    prefix="/applicants/me/resumes",
    tags=["Resumes"],
    responses=COMMON_ERROR_RESPONSES,
)


def build_resume_download_response(data: bytes, resume: Resume) -> Response:
    encoded = quote(resume.original_filename)
    disposition = f"attachment; filename=\"{resume.original_filename}\"; filename*=UTF-8''{encoded}"
    return Response(
        content=data,
        media_type=resume.content_type,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/upload",
    response_model=ResumeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a new immutable CV version (PDF or DOCX)",
)
async def upload_resume(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> ResumeResponse:
    data = await file.read()
    return service.upload_resume(
        db,
        profile.id,
        storage,
        filename=file.filename,
        data=data,
        title=title,
    )


@router.get("/list", response_model=list[ResumeResponse], summary="List active CV versions")
def list_resumes(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[ResumeResponse]:
    return service.list_resumes(db, profile.id)


@router.get(
    "/{resume_id}/detail",
    response_model=ResumeResponse,
    summary="Get CV metadata",
)
def get_resume(
    resume_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ResumeResponse:
    resume = service.get_active_resume_or_404(db, profile.id, resume_id)
    return service.to_resume_response(resume)


@router.get(
    "/{resume_id}/download",
    summary="Download CV file",
)
def download_resume(
    resume_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
    storage: FileStorage = Depends(get_storage),
) -> Response:
    resume = service.get_active_resume_or_404(db, profile.id, resume_id)
    data = service.read_resume_bytes(storage, resume)
    return build_resume_download_response(data, resume)


@router.delete(
    "/{resume_id}/del",
    response_model=MessageResponse,
    summary="Soft-delete a CV version (retained for existing applications)",
)
def delete_resume(
    resume_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.soft_delete_resume(db, profile.id, resume_id)
    return MessageResponse(message="CV deleted successfully.")
