from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from accounts import service
from accounts.dependencies import get_current_user
from accounts.models import User
from accounts.schemas import (
    ChangePasswordRequest,
    MeResponse,
    TokenPairResponse,
    UpdateMeRequest,
    UserResponse,
)
from core.dependencies import get_db
from core.responses import COMMON_ERROR_RESPONSES

router = APIRouter(prefix="/users", tags=["Users"], responses=COMMON_ERROR_RESPONSES)


@router.get("/me", response_model=MeResponse, summary="Get the authenticated user profile")
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeResponse:
    return service.get_me(db, current_user.id)


@router.patch(
    "/update", response_model=UserResponse, summary="Update the authenticated user profile"
)
def update_me(
    payload: UpdateMeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserResponse:
    updated = service.update_me(db, current_user, payload)
    return UserResponse.model_validate(updated)


@router.post(
    "/change-password",
    response_model=TokenPairResponse,
    summary="Change password and rotate active sessions",
)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TokenPairResponse:
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    return service.change_password(
        db,
        current_user,
        payload,
        ip_address=ip_address,
        user_agent=user_agent,
    )
