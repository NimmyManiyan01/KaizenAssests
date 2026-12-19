"""Persistence for the independent HSE workspace."""

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, GUID


class PermitTemplate(Base):
    __tablename__ = "hse_permit_template"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    checks: Mapped[list[dict]] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    demo_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    field_schema: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")


class WorkPermit(Base):
    __tablename__ = "hse_work_permit"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    number: Mapped[str] = mapped_column(String(40), unique=True)
    permit_type: Mapped[str] = mapped_column(ForeignKey("hse_permit_template.code", ondelete="RESTRICT"))
    template_name: Mapped[str] = mapped_column(String(100))
    template_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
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
    requester_name: Mapped[str | None] = mapped_column(String(180), nullable=True)
    requester_designation: Mapped[str | None] = mapped_column(String(180), nullable=True)
    contractor_company: Mapped[str | None] = mapped_column(String(180), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(180), nullable=True)
    plant: Mapped[str | None] = mapped_column(String(120), nullable=True)
    area: Mapped[str | None] = mapped_column(String(120), nullable=True)
    zone: Mapped[str | None] = mapped_column(String(120), nullable=True)
    work_location: Mapped[str | None] = mapped_column(String(180), nullable=True)
    project_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    risk_assessment_reference: Mapped[str | None] = mapped_column(String(180), nullable=True)
    associated_equipment: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_ppe: Mapped[str | None] = mapped_column(Text, nullable=True)
    supporting_files: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    requester_declaration: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    requester_signed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requester_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[UUID] = mapped_column(GUID)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    approved_by: Mapped[str | None] = mapped_column(String(128))
    decision_note: Mapped[str | None] = mapped_column(Text)
    demo_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    actioner_id: Mapped[UUID | None] = mapped_column(GUID, nullable=True, index=True)
    actioner_name: Mapped[str | None] = mapped_column(String(180), nullable=True)
    high_risk_activity: Mapped[str | None] = mapped_column(String(180), nullable=True)
    additional_controls: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachment_name: Mapped[str | None] = mapped_column(String(256))
    attachment: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class PermitImage(Base):
    """Site photographs and the requester signature of a work permit."""

    __tablename__ = "hse_permit_image"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    permit_id: Mapped[UUID] = mapped_column(GUID, ForeignKey("hse_work_permit.id", ondelete="RESTRICT"), index=True)
    purpose: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(256))
    media_type: Mapped[str] = mapped_column(String(32))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class HseMasterData(Base):
    """Selectable sites, contractors, zones, areas and high risk activities."""

    __tablename__ = "hse_master_data"
    __table_args__ = (UniqueConstraint("kind", "parent", "name_key", name="uq_hse_master_data_entry"),)

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120))
    parent: Mapped[str] = mapped_column(String(120), default="", server_default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class WorkPermitHistory(Base):
    __tablename__ = "hse_work_permit_history"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    permit_id: Mapped[UUID] = mapped_column(GUID, ForeignKey("hse_work_permit.id", ondelete="RESTRICT"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(128))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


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


class HseEquipmentCategory(Base):
    """Equipment categories. The code is part of the tracking ID, so it is fixed once used."""

    __tablename__ = "hse_equipment_category"
    __table_args__ = (UniqueConstraint("name_key", name="uq_hse_equipment_category_name"),
                      UniqueConstraint("code", name="uq_hse_equipment_category_code"))

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(6))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class HseEquipmentCounter(Base):
    """Last tracking number issued per category code, kept so numbers are never reused."""

    __tablename__ = "hse_equipment_counter"

    category: Mapped[str] = mapped_column(String(12), primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer)


class HseAttachment(Base):
    __tablename__ = "hse_attachment"

    id: Mapped[UUID] = mapped_column(GUID, primary_key=True, default=uuid4)
    record_id: Mapped[UUID] = mapped_column(GUID, ForeignKey("hse_record.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(256))
    media_type: Mapped[str] = mapped_column(String(32))
    purpose: Mapped[str] = mapped_column(String(16))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
