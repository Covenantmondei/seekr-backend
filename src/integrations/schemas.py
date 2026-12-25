from datetime import datetime

from pydantic import BaseModel


class GoogleAuthUrlResponse(BaseModel):
    authorization_url: str
    expires_in: int


class GoogleConnectionStatusResponse(BaseModel):
    connected: bool
    google_email: str | None = None
    calendar_id: str | None = None
    token_expires_at: datetime | None = None
