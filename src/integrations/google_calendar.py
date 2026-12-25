import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from core.database import ensure_utc


@dataclass(frozen=True)
class CalendarEventResult:
    event_id: str
    calendar_id: str
    meet_link: str | None


def _extract_meet_link(event: dict[str, Any]) -> str | None:
    if event.get("hangoutLink"):
        return str(event["hangoutLink"])
    conference = event.get("conferenceData") or {}
    for entry in conference.get("entryPoints") or []:
        if entry.get("entryPointType") == "video" and entry.get("uri"):
            return str(entry["uri"])
    return None


def _build_event_body(
    *,
    summary: str,
    description: str | None,
    scheduled_at: datetime,
    duration_minutes: int,
    attendee_emails: list[str],
    include_meet: bool = False,
) -> dict[str, Any]:
    start = ensure_utc(scheduled_at)
    end = start + timedelta(minutes=duration_minutes)
    body: dict[str, Any] = {
        "summary": summary,
        "start": {"dateTime": start.isoformat(), "timeZone": "UTC"},
        "end": {"dateTime": end.isoformat(), "timeZone": "UTC"},
        "attendees": [{"email": email} for email in sorted(set(attendee_emails))],
    }
    if description:
        body["description"] = description
    if include_meet:
        body["conferenceData"] = {
            "createRequest": {
                "requestId": uuid.uuid4().hex,
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
    return body


def create_meet_event(
    credentials: Credentials,
    calendar_id: str,
    *,
    summary: str,
    description: str | None,
    scheduled_at: datetime,
    duration_minutes: int,
    attendee_emails: list[str],
) -> CalendarEventResult:
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    body = _build_event_body(
        summary=summary,
        description=description,
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        attendee_emails=attendee_emails,
        include_meet=True,
    )
    event = (
        service.events()
        .insert(
            calendarId=calendar_id,
            body=body,
            conferenceDataVersion=1,
            sendUpdates="all",
        )
        .execute()
    )
    return CalendarEventResult(
        event_id=str(event["id"]),
        calendar_id=calendar_id,
        meet_link=_extract_meet_link(event),
    )


def update_meet_event(
    credentials: Credentials,
    calendar_id: str,
    event_id: str,
    *,
    summary: str,
    description: str | None,
    scheduled_at: datetime,
    duration_minutes: int,
    attendee_emails: list[str],
) -> CalendarEventResult:
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    body = _build_event_body(
        summary=summary,
        description=description,
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        attendee_emails=attendee_emails,
        include_meet=False,
    )
    event = (
        service.events()
        .patch(
            calendarId=calendar_id,
            eventId=event_id,
            body=body,
            sendUpdates="all",
        )
        .execute()
    )
    return CalendarEventResult(
        event_id=str(event["id"]),
        calendar_id=calendar_id,
        meet_link=_extract_meet_link(event),
    )


def delete_meet_event(
    credentials: Credentials,
    calendar_id: str,
    event_id: str,
) -> None:
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    service.events().delete(
        calendarId=calendar_id,
        eventId=event_id,
        sendUpdates="all",
    ).execute()
