import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from accounts.dependencies import get_current_user, require_applicant
from accounts.models import User
from applicants import service
from applicants.models import ApplicantProfile
from applicants.schemas import (
    ApplicantProfileBaseResponse,
    ApplicantProfileResponse,
    ApplicantProfileUpdateRequest,
    ApplicantSkillResponse,
    ApplicantSkillsReplaceRequest,
    CertificationCreateRequest,
    CertificationResponse,
    CertificationUpdateRequest,
    EducationCreateRequest,
    EducationResponse,
    EducationUpdateRequest,
    WorkExperienceCreateRequest,
    WorkExperienceResponse,
    WorkExperienceUpdateRequest,
)
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES, MessageResponse

router = APIRouter(prefix="/applicants/me", tags=["Applicants"], responses=COMMON_ERROR_RESPONSES)


@router.post(
    "/new",
    response_model=ApplicantProfileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an applicant profile for the current user",
)
def create_my_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicantProfileResponse:
    return service.create_applicant_profile(db, current_user)


@router.get(
    "/profile",
    response_model=ApplicantProfileResponse,
    summary="Get full applicant profile with career history, skills, and active CVs",
)
def get_my_profile(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicantProfileResponse:
    return service.get_full_profile(db, profile.id)


@router.patch(
    "/update",
    response_model=ApplicantProfileBaseResponse,
    summary="Update applicant profile summary fields",
)
def update_my_profile(
    payload: ApplicantProfileUpdateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> ApplicantProfileBaseResponse:
    return ApplicantProfileBaseResponse.model_validate(service.update_profile(db, profile, payload))


# --- Education ---


@router.post(
    "/education/add",
    response_model=EducationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an education entry",
)
def add_education(
    payload: EducationCreateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> EducationResponse:
    return EducationResponse.model_validate(service.add_education(db, profile.id, payload))


@router.get(
    "/education/list", response_model=list[EducationResponse], summary="List education entries"
)
def list_education(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[EducationResponse]:
    return [
        EducationResponse.model_validate(item) for item in service.list_education(db, profile.id)
    ]


@router.patch(
    "/education/{item_id}/update",
    response_model=EducationResponse,
    summary="Update an education entry",
)
def update_education(
    item_id: uuid.UUID,
    payload: EducationUpdateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> EducationResponse:
    return EducationResponse.model_validate(
        service.update_education(db, profile.id, item_id, payload)
    )


@router.delete(
    "/education/{item_id}/del",
    response_model=MessageResponse,
    summary="Delete an education entry",
)
def delete_education(
    item_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.delete_education(db, profile.id, item_id)
    return MessageResponse(message="Education entry deleted.")


# --- Work experiences ---


@router.post(
    "/work-experiences/add",
    response_model=WorkExperienceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a work experience entry",
)
def add_work_experience(
    payload: WorkExperienceCreateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> WorkExperienceResponse:
    return WorkExperienceResponse.model_validate(
        service.add_work_experience(db, profile.id, payload)
    )


@router.get(
    "/work-experiences/list",
    response_model=list[WorkExperienceResponse],
    summary="List work experience entries",
)
def list_work_experiences(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[WorkExperienceResponse]:
    return [
        WorkExperienceResponse.model_validate(item)
        for item in service.list_work_experiences(db, profile.id)
    ]


@router.patch(
    "/work-experiences/{item_id}/update",
    response_model=WorkExperienceResponse,
    summary="Update a work experience entry",
)
def update_work_experience(
    item_id: uuid.UUID,
    payload: WorkExperienceUpdateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> WorkExperienceResponse:
    return WorkExperienceResponse.model_validate(
        service.update_work_experience(db, profile.id, item_id, payload)
    )


@router.delete(
    "/work-experiences/{item_id}/del",
    response_model=MessageResponse,
    summary="Delete a work experience entry",
)
def delete_work_experience(
    item_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.delete_work_experience(db, profile.id, item_id)
    return MessageResponse(message="Work experience entry deleted.")


# --- Certifications ---


@router.post(
    "/certifications/add",
    response_model=CertificationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a certification entry",
)
def add_certification(
    payload: CertificationCreateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> CertificationResponse:
    return CertificationResponse.model_validate(service.add_certification(db, profile.id, payload))


@router.get(
    "/certifications/all",
    response_model=list[CertificationResponse],
    summary="List certification entries",
)
def list_certifications(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[CertificationResponse]:
    return [
        CertificationResponse.model_validate(item)
        for item in service.list_certifications(db, profile.id)
    ]


@router.patch(
    "/certifications/{item_id}/update",
    response_model=CertificationResponse,
    summary="Update a certification entry",
)
def update_certification(
    item_id: uuid.UUID,
    payload: CertificationUpdateRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> CertificationResponse:
    return CertificationResponse.model_validate(
        service.update_certification(db, profile.id, item_id, payload)
    )


@router.delete(
    "/certifications/{item_id}/del",
    response_model=MessageResponse,
    summary="Delete a certification entry",
)
def delete_certification(
    item_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.delete_certification(db, profile.id, item_id)
    return MessageResponse(message="Certification deleted.")


# --- Skills ---


@router.get(
    "/skills/list",
    response_model=list[ApplicantSkillResponse],
    summary="List applicant skills",
)
def list_skills(
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[ApplicantSkillResponse]:
    return service.list_applicant_skills(db, profile.id)


@router.put(
    "/skills/update",
    response_model=list[ApplicantSkillResponse],
    summary="Replace all applicant skills",
)
def replace_skills(
    payload: ApplicantSkillsReplaceRequest,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> list[ApplicantSkillResponse]:
    return service.replace_applicant_skills(db, profile.id, payload.skills)


@router.delete(
    "/skills/{skill_id}/del",
    response_model=MessageResponse,
    summary="Remove a skill from applicant profile",
)
def delete_skill(
    skill_id: uuid.UUID,
    profile: ApplicantProfile = Depends(require_applicant),
    db: Session = Depends(get_db),
) -> MessageResponse:
    service.delete_applicant_skill(db, profile.id, skill_id)
    return MessageResponse(message="Skill removed from profile.")
