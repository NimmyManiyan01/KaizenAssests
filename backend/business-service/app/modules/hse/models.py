"""Persistence for the independent HSE workspace."""

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, GUID


class PermitTemplate(Base):
    __tablename__ = "hse_permit_template"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    checks: Mapped[list[dict]] = mapped_column(JSON)


class WorkPermit(Base):
    __tablename__ = "hse_work_permit"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    number: Mapped[str] = mapped_column(String(40), unique=True)
    permit_type: Mapped[str] = mapped_column(ForeignKey("hse_permit_template.code", ondelete="RESTRICT"))
    template_name: Mapped[str] = mapped_column(String(100))
    checks: Mapped[list[dict]] = mapped_column(JSON)
    responses: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), index=True)
    description: Mapped[str] = mapped_column(Text)
    location: Mapped[str] = mapped_column(String(180))
    responsible_person: Mapped[str] = mapped_column(String(180))
    worker_count: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    remarks: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[UUID] = mapped_column(GUID)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    approved_by: Mapped[str | None] = mapped_column(String(128))
    decision_note: Mapped[str | None] = mapped_column(Text)
    attachment_name: Mapped[str | None] = mapped_column(String(256))
    attachment: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class HseRecord(Base):
    __tablename__ = "hse_record"
    __table_args__ = (UniqueConstraint("scope_key", name="uq_hse_record_scope"),)

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    number: Mapped[str] = mapped_column(String(40), unique=True)
    module: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(String(180))
    location: Mapped[str] = mapped_column(String(180))
    event_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict] = mapped_column(JSON)
    related_id: Mapped[UUID | None] = mapped_column(GUID, ForeignKey("hse_record.id", ondelete="RESTRICT"), index=True)
    scope_key: Mapped[str | None] = mapped_column(String(220))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class HseAttachment(Base):
    __tablename__ = "hse_attachment"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    record_id: Mapped[UUID] = mapped_column(GUID, ForeignKey("hse_record.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(256))
    media_type: Mapped[str] = mapped_column(String(32))
    purpose: Mapped[str] = mapped_column(String(16))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
