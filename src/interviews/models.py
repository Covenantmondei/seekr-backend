import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from applications.models import Application
    from organisations.models import OrganisationMember


class InterviewType(StrEnum):
    PHYSICAL = "physical"
    VIDEO = "video"
    TELEPHONE = "telephone"


class InterviewStatus(StrEnum):
    SCHEDULED = "scheduled"
    RESCHEDULED = "rescheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class InterviewRecommendation(StrEnum):
    STRONG_YES = "strong_yes"
    YES = "yes"
    NEUTRAL = "neutral"
    NO = "no"
    STRONG_NO = "strong_no"


class GoogleSyncStatus(StrEnum):
    SYNCED = "synced"
    NOT_CONNECTED = "not_connected"
    FAILED = "failed"
    MANUAL = "manual"
    NOT_APPLICABLE = "not_applicable"


class Interview(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interviews"

    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    scheduled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    interview_type: Mapped[InterviewType] = mapped_column(
        Enum(InterviewType, native_enum=False, length=24),
        nullable=False,
    )
    status: Mapped[InterviewStatus] = mapped_column(
        Enum(InterviewStatus, native_enum=False, length=24),
        default=InterviewStatus.SCHEDULED,
        index=True,
        nullable=False,
    )
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=False,
    )
    duration_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    location_or_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    google_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    google_calendar_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_meet_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    google_sync_status: Mapped[GoogleSyncStatus | None] = mapped_column(
        Enum(GoogleSyncStatus, native_enum=False, length=24),
        nullable=True,
    )
    google_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_connected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    application: Mapped["Application"] = relationship(back_populates="interviews")
    interviewers: Mapped[list["InterviewInterviewer"]] = relationship(
        back_populates="interview",
        cascade="all, delete-orphan",
    )


class InterviewInterviewer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interview_interviewers"
    __table_args__ = (
        UniqueConstraint("interview_id", "member_id", name="uq_interview_interviewers_pair"),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("interviews.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organisation_members.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    interview: Mapped["Interview"] = relationship(back_populates="interviewers")
    member: Mapped["OrganisationMember"] = relationship(back_populates="interview_assignments")
    feedback: Mapped["InterviewFeedback | None"] = relationship(
        back_populates="assignment",
        uselist=False,
        cascade="all, delete-orphan",
    )


class InterviewFeedback(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "interview_feedback"

    interview_interviewer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("interview_interviewers.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recommendation: Mapped[InterviewRecommendation] = mapped_column(
        Enum(InterviewRecommendation, native_enum=False, length=24),
        nullable=False,
    )
    strengths: Mapped[str | None] = mapped_column(Text, nullable=True)
    concerns: Mapped[str | None] = mapped_column(Text, nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    assignment: Mapped["InterviewInterviewer"] = relationship(back_populates="feedback")
