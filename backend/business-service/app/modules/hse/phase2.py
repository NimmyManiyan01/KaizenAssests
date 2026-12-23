"""Authenticated HSE registers, files and operational summaries."""
import csv
import io
import os
from collections import Counter, defaultdict
from hashlib import sha256
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from json import dumps
from typing import Annotated, Literal, get_args
from urllib.parse import quote
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from app.common.business_time import IST, ist_today, in_ist
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.gate.application.asn_attachments import MAX_BYTES, attachment_format
from app.modules.hse.models import HseAttachment, HseEquipmentCategory, HseEquipmentCounter, HseMasterData, HseRecord, WorkPermit
from app.modules.hse.registers import REGISTERS, validate_data
from app.modules.hse.phase3 import ATTENDANCE_MODULES, EXTERNAL_ROLES, Participant, attendance, next_sop_status, visible_sop
from app.modules.hse.exports import excel_report, pdf_report
from app.modules.hse.router import PERMIT_NOTICE, _read, _write, checklist_reader, _status as permit_status
from app.security.dependencies import CurrentUser, get_current_user
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

router = APIRouter(prefix="/api/v1/hse", tags=["HSE"])
STATES = {
    "observations": {"Open": "Assigned", "Assigned": "In Progress", "In Progress": "Pending Verification", "Pending Verification": "Closed", "Closed": "Open"},
    "incidents": {"Reported": "Under Investigation", "Under Investigation": "Corrective Action", "Corrective Action": "Pending Verification", "Pending Verification": "Closed", "Closed": "Under Investigation"},
    "near-misses": {"Reported": "Assigned", "Assigned": "In Progress", "In Progress": "Pending Verification", "Pending Verification": "Closed", "Closed": "Reported"},
}
LEGACY_STATES = {
    "observations": {"Verification": "Pending Verification"},
    "incidents": {"Investigating": "Under Investigation"},
    "near-misses": {"Investigating": "Assigned", "Corrective Action": "In Progress"},
}
EQUIPMENT_STATES = {"Active": "Inactive", "Inactive": "Active"}
MasterKind = Literal["site", "contractor", "zone", "area", "high_risk_activity"]
PAYLOAD_LIMIT = 200_000  # Fits 200 attendees plus every long text field.
TRACKING_PREFIX = "CHK-EQ-"
QR_PREFIX = "WAREHUB:HSE:EQUIPMENT:"  # Labels printed before the QR held the tracking ID.


class RecordInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="", max_length=180)
    location: str = Field(default="", max_length=180)
    event_date: date
    status: str = ""
    data: dict = Field(default_factory=dict)
    related_id: UUID | None = None
    attendance: list[Participant] | None = Field(default=None, max_length=200)


class TransitionInput(BaseModel):
    status: str
    remarks: str = Field(default="", max_length=4000)


def definition(module):
    if module not in REGISTERS:
        raise HTTPException(404, "HSE register not found")
    return REGISTERS[module]


def visible_status(row, today):
    if row.module == "training" and row.status == "Scheduled":
        return "Planned"
    if row.module == "toolbox" and row.status == "Recorded":
        return "Completed"
    if row.module != "inspections":
        return LEGACY_STATES.get(row.module, {}).get(row.status, row.status)
    if row.data["result"] != "Passed":
        return "Failed" if row.data["result"] == "Failed" else "Inspection Pending"
    expiry = date.fromisoformat(row.data["expiry_date"])
    if expiry < today:
        return "Expired"
    if date.fromisoformat(row.data.get("valid_from", row.event_date.isoformat())) > today:
        return "Inspection Pending"
    return "Expiring Soon" if (expiry - today).days <= max(reminder_days()) else "Valid"


def reminder_days():
    try:
        days = tuple(sorted({int(item) for item in os.getenv("HSE_INSPECTION_REMINDER_DAYS", "30,15,7,1,0").split(",")}))
        if days and min(days) >= 0:
            return days
    except ValueError:
        pass
    return (0, 1, 7, 15, 30)


def summary(row, today):
    result = dict(id=row.id, module=row.module, number=row.number, title=row.title, location=row.location,
                  event_date=row.event_date, status=visible_status(row, today), related_id=row.related_id,
                  created_by=row.created_by, updated_at=row.updated_at)
    if row.module == "inspections":
        result.update(certificate_number=row.data.get("certificate_number"), expiry_date=row.data.get("expiry_date"))
    elif row.module == "equipment":
        result["category"] = row.data.get("category", "")
    return result


def restricted_summary(item, user):
    if item["module"] == "incidents" and user.roles == ["HEAD_ADMIN"]:
        return dict(item, title=item["number"], created_by="")
    return item


async def read_record(db, record_id, module=None, *, lock=False):
    query = select(HseRecord).where(HseRecord.id == record_id)
    if module:
        query = query.where(HseRecord.module == module)
    record = await db.scalar(query.with_for_update() if lock else query)
    if record is None:
        raise HTTPException(404, "HSE record not found")
    return record


async def next_tracking_id(db, code):
    """CHK-EQ-<CODE>-<0001>, numbered per category code. The counter row is locked until commit."""
    insert = (postgresql if db.get_bind().dialect.name == "postgresql" else sqlite).insert(HseEquipmentCounter)
    number = await db.scalar(insert.values(category=code, last_number=1).on_conflict_do_update(
        index_elements=[HseEquipmentCounter.category], set_={"last_number": HseEquipmentCounter.last_number + 1},
    ).returning(HseEquipmentCounter.last_number))
    return f"{TRACKING_PREFIX}{code}-{number:04d}"


def tpi_status(certifications):
    """The worst result across the latest completed inspection of each type."""
    order = ("Failed", "Expired", "Expiring Soon", "Inspection Pending", "Valid")
    if not certifications:
        return dict(status="Not inspected", title=None, expiry_date=None, days=None)
    worst = min(certifications, key=lambda item: (order.index(item["status"]), item["expiry_date"] or ""))
    expiry = worst["expiry_date"]
    return dict(status=worst["status"], title=worst["title"], expiry_date=expiry,
                days=(date.fromisoformat(expiry) - ist_today()).days if expiry else None)


async def detail(db, row, user):
    if not visible_sop(row, user, ist_today()):
        raise HTTPException(404, "HSE record not found")
    sensitive = row.module == "incidents" and user.roles == ["HEAD_ADMIN"]
    data = {key: value for key, value in row.data.items() if not key.startswith("_")}
    if sensitive:
        data = {key: value for key, value in data.items() if key in ("classification", "severity", "time")}
    result = dict(restricted_summary(summary(row, ist_today()), user), data=data, sensitive_restricted=sensitive,
                  attachments=[], history=[])
    transitions = EQUIPMENT_STATES if row.module == "equipment" else STATES.get(row.module, {})
    result["next_status"] = (transitions.get(result["status"])
                             if user.roles == ["SAFETY_ENGINEER"] else None)
    if row.module in ATTENDANCE_MODULES:
        if user.roles == ["SAFETY_ENGINEER"]:
            result["attendance"] = row.data.get("_attendance", [])
        else:
            for field in ("participants", "assessment"):
                result["data"].pop(field, None)
    if row.module in (*STATES, "hours", "sops") and not sensitive and (
        row.module != "sops" or user.roles == ["SAFETY_ENGINEER"]
    ):
        events = await db.scalars(select(SystemAuditLogModel).where(
            SystemAuditLogModel.module == "HSE", SystemAuditLogModel.target_reference == row.number,
        ).order_by(SystemAuditLogModel.occurred_at, SystemAuditLogModel.id))
        result["workflow_history"] = [dict(id=event.id, at=event.occurred_at, actor=event.actor_username,
                                           action=event.action, **(event.details or {})) for event in events]
        result["verified"] = row.data.get("_verification")
        result["completed_on"] = row.data.get("_completed_on")
    if not sensitive and not (row.module in ATTENDANCE_MODULES and user.roles == ["HEAD_ADMIN"]):
        attachments = (await db.scalars(select(HseAttachment).where(HseAttachment.record_id == row.id))).all()
        result["attachments"] = [dict(id=file.id, name=file.name, media_type=file.media_type, purpose=file.purpose) for file in attachments]
    if row.module == "equipment":
        result["qr"] = row.number
        query = select(HseRecord).where(HseRecord.module == "inspections", HseRecord.related_id == row.id)
        inspections = (await db.scalars(query.order_by(HseRecord.event_date.desc(), HseRecord.created_at.desc(), HseRecord.number.desc()))).all()
        result["history"] = [summary(item, ist_today()) for item in inspections]
        latest = latest_completed_inspections([{"record": item} for item in inspections])
        result["certifications"] = [summary(item, ist_today()) for item in inspections if item.id in latest]
        result["tpi"] = tpi_status(result["certifications"])
    elif row.module == "inspections":
        equipment = await read_record(db, row.related_id, "equipment")
        result["equipment"] = summary(equipment, ist_today())
    elif row.module == "sops":
        root = row.related_id or row.id
        result["sop_number"] = (await read_record(db, root, "sops")).number
        result["next_status"] = next_sop_status(row, user)
        result["return_status"] = "Draft" if result["next_status"] == "Approved" else None
        result["approval"] = row.data.get("_approval", {})
        query = select(HseRecord).where(HseRecord.module == "sops", (HseRecord.id == root) | (HseRecord.related_id == root))
        result["history"] = [dict(summary(item, ist_today()), version=item.data["version"]) for item in
                             (await db.scalars(query.order_by(HseRecord.created_at.desc()))).all()
                             if visible_sop(item, user, ist_today())]
    return result


async def equipment_certifications(db, references):
    numbers = {value.strip().upper() for value in references.replace("\n", ",").split(",")
               if value.strip().upper().startswith((TRACKING_PREFIX, "EQ-"))}
    if not numbers:
        return []
    equipment = (await db.scalars(select(HseRecord).where(
        HseRecord.module == "equipment", HseRecord.number.in_(numbers),
    ))).all()
    by_equipment = defaultdict(list)
    for item in await db.scalars(select(HseRecord).where(
        HseRecord.module == "inspections", HseRecord.related_id.in_([row.id for row in equipment]),
    )):
        by_equipment[item.related_id].append(item)
    result = []
    for row in equipment:
        inspections = by_equipment[row.id]
        latest = latest_completed_inspections([{"record": item} for item in inspections])
        result.append(dict(number=row.number, name=row.title, status=row.status, inspections=[
            summary(item, ist_today()) for item in inspections if item.id in latest
        ]))
    return result


def audit(request, db, user, row, action, code, previous=None, **extra):
    request.state.audit_written = True
    db.add(SystemAuditLogModel(actor_username=user.username, actor_employee_id=user.subject,
        actor_roles=",".join(user.roles), module="HSE", action=action, request_path=request.url.path,
        target_reference=row.number, status_code=code, result="SUCCESS",
        details={"register": row.module, "previous_status": previous, "status": row.status, **extra}))


async def save_files(db, row, files, purpose):
    if not files:
        return
    if purpose not in REGISTERS[row.module]["files"] or len(files) > 5:
        raise HTTPException(422, "Select a supported attachment category and upload up to five files")
    existing = await db.scalar(select(func.count()).select_from(HseAttachment).where(HseAttachment.record_id == row.id))
    if existing + len(files) > 20:
        raise HTTPException(422, "A record can hold up to 20 attachments")
    if row.module == "sops":
        if len(files) != 1:
            raise HTTPException(422, "Upload a single PDF for an SOP revision")
        # Only drafts reach this point, so a returned draft can carry a corrected PDF.
        await db.execute(delete(HseAttachment).where(HseAttachment.record_id == row.id))
    for upload in files:
        name = upload.filename or ""
        fmt = attachment_format(name)
        if not fmt or len(name) > 256 or any(ord(char) < 32 or char in "/\\" for char in name):
            raise HTTPException(422, "Upload a PDF, PNG or JPEG with a valid filename")
        prefix, media_type = fmt
        if (purpose == "photos" and not media_type.startswith("image/")) or (purpose == "sop" and media_type != "application/pdf"):
            raise HTTPException(422, "Photos must be PNG or JPEG and SOP documents must be PDF")
        contents = await upload.read(MAX_BYTES + 1)
        if len(contents) > MAX_BYTES or not contents.startswith(prefix):
            raise HTTPException(422, "The file must match its declared type and be 2 MB or smaller")
        db.add(HseAttachment(record_id=row.id, name=name, media_type=media_type, purpose=purpose, content=contents))


async def write_record(module, request, user, db, payload, files, purpose, row=None):
    spec = definition(module)
    try:
        values = RecordInput.model_validate_json(payload)
    except ValidationError as exc:
        raise HTTPException(422, "Enter a valid date, title, and record fields") from exc
    editing = row is not None
    data = validate_data(module, values.data)
    old_data = row.data if editing else {}
    if module == "equipment":
        # Locked so the category cannot be changed or removed while it is being used.
        category = await db.scalar(select(HseEquipmentCategory).where(
            HseEquipmentCategory.name == data["category"]).with_for_update())
        if category is None or not category.active and old_data.get("category") != category.name:
            raise HTTPException(422, "Select an equipment category from the list")
    if module in STATES:
        if editing and visible_status(row, ist_today()) == "Pending Verification":
            raise HTTPException(409, "Verify the submitted evidence or return it before editing")
        if data.get("assignee_username"):
            assignee = await db.scalar(select(UserAccountModel).where(
                UserAccountModel.username == data["assignee_username"], UserAccountModel.status == "ACTIVE",
                ~UserAccountModel.role.in_(("HEAD_ADMIN", "SYSTEM_ADMIN", "SUPPLIER", "SUPPLIER_ADMIN", "SUPPLIER_USER")),
            ))
            if not assignee:
                raise HTTPException(422, "Select an active staff username")
            data["_assignee_id"] = str(assignee.id)
        for key in ("_completed_on", "_verification", "_previous_evidence"):
            if key in old_data:
                data[key] = old_data[key]
    if editing and (row.status in ("Closed", "Published", "Superseded", "Archived") or module == "sops" and row.status != "Draft"):
        raise HTTPException(409, "Reopen closed records or create a new SOP revision")
    if not values.title and spec["title_label"]:
        raise HTTPException(422, f"{spec['title_label']} is required")
    if not values.location and spec["location_label"]:
        raise HTTPException(422, f"{spec['location_label']} is required")
    related_id = values.related_id
    location = values.location
    if module == "inspections":
        if not related_id:
            raise HTTPException(422, "Select registered HSE equipment")
        equipment = await read_record(db, related_id, "equipment")
        location = equipment.location
        expiry = data.get("expiry_date")
        validity_start = data.get("valid_from", values.event_date.isoformat())
        if data["result"] != "Pending" and not all(data.get(key) for key in ("agency", "inspector")):
            raise HTTPException(422, "Completed inspections require agency and inspector")
        if data["result"] == "Passed" and (not expiry or not data.get("certificate_number")):
            raise HTTPException(422, "A passed inspection requires a certificate number and expiry date")
        if validity_start < values.event_date.isoformat() or expiry and expiry < validity_start:
            raise HTTPException(422, "Validity must begin on or after inspection and end on or after its start")
    elif module == "sops":
        if date.fromisoformat(data["review_date"]) < values.event_date:
            raise HTTPException(422, "Review date cannot precede the effective date")
        if editing:
            related_id = row.related_id
        if related_id:
            parent = await read_record(db, related_id, "sops")
            related_id = parent.related_id or parent.id
            await read_record(db, related_id, "sops", lock=True)
            relatives = (await db.scalars(select(HseRecord).where(HseRecord.module == "sops",
                (HseRecord.id == related_id) | (HseRecord.related_id == related_id)))).all()
            if any((not editing or item.id != row.id) and item.data["version"].casefold() == data["version"].casefold()
                   for item in relatives):
                raise HTTPException(409, "That SOP version already exists")
    elif related_id:
        raise HTTPException(422, "This register does not accept related records")
    if editing and row.data.get("reopen_reason"):
        data["reopen_reason"] = row.data["reopen_reason"]
    if module in ATTENDANCE_MODULES:
        if values.attendance is not None:
            entries = await attendance(db, values.attendance, old_data.get("_attendance", []))
            data["_attendance"] = entries
            present = [item for item in entries if item["status"] == "Present"]
            if module == "training":
                data["employees"] = sum(item["employee_id"] is not None for item in present)
                data["contractors"] = len(present) - data["employees"]
            else:
                data["attendees"] = len(present)
            data.pop("participants", None)
        else:
            for key in ("_attendance", "participants", "employees", "contractors", "attendees"):
                if key in old_data:
                    data.setdefault(key, old_data[key])
    elif values.attendance is not None:
        raise HTTPException(422, "This register does not accept attendance")
    previous = visible_status(row, ist_today()) if editing else None
    status = (values.status or previous or spec["statuses"][0]) if module in ("equipment", "training") else previous or spec["statuses"][0]
    if status not in spec["statuses"]:
        raise HTTPException(422, "Select a valid status")
    if not editing:
        record_id = uuid4()
        number = (await next_tracking_id(db, category.code) if module == "equipment"
                  else f"{spec['prefix']}-{record_id.hex[:16].upper()}")
        row = HseRecord(id=record_id, number=number,
                        module=module, created_by=user.username)
        db.add(row)
    row.title, row.location, row.event_date = values.title or location, location, values.event_date
    row.data, row.status, row.related_id = data, status, related_id
    if module == "hours":
        def scope(place, fields):
            return tuple(" ".join((value or "").casefold().split()) for value in
                         (place, fields.get("plant"), fields.get("area"), fields.get("company")))

        day = values.event_date.isoformat()
        scope_values = scope(location, data)
        with db.no_autoflush:
            if db.get_bind().dialect.name == "postgresql":
                await db.execute(text("SELECT pg_advisory_xact_lock(171826374, hashtext(:day))"), {"day": day})
            same_day = await db.scalars(select(HseRecord).where(
                HseRecord.module == "hours", HseRecord.event_date == values.event_date, HseRecord.id != row.id,
            ))
            for existing in same_day:
                other = scope(existing.location, existing.data)
                if scope_values[0] == other[0] and all(a == b or not a or not b for a, b in zip(scope_values[1:], other[1:])):
                    raise HTTPException(409, "A working-hours record overlaps this date and reporting scope")
        row.scope_key = f"hours:{day}:{sha256(repr(scope_values).encode()).hexdigest()}"
    row.updated_at = datetime.now(timezone.utc)
    try:
        await db.flush()
    except IntegrityError as exc:
        if module == "hours":
            raise HTTPException(409, "A working-hours record already exists for this date and area") from exc
        raise
    await save_files(db, row, files, purpose)
    if module == "inspections" and data["result"] == "Passed":
        await db.flush()
        if not await db.scalar(select(HseAttachment.id).where(
            HseAttachment.record_id == row.id, HseAttachment.purpose == "certificate").limit(1)):
            raise HTTPException(422, "Upload the passed inspection certificate")
    changes = {key: {"before": old_data.get(key), "after": data.get(key)}
               for key in ("responsible", "assignee_username", "assignee_instructions", "corrective_action",
                           "target_date", "findings", "root_cause")
               if old_data.get(key) != data.get(key)}
    audit(request, db, user, row, "HSE_RECORD_EDITED" if editing else "HSE_RECORD_CREATED", 200 if editing else 201, previous,
          **({"changes": changes} if module in STATES else
             {"changes": {key: {"before": old_data.get(key), "after": data.get(key)}
                          for key in ("employees", "contractors", "regular_hours", "overtime_hours", "total_hours", "company")
                          if old_data.get(key) != data.get(key)}} if module == "hours" else
             {"attendance_before": old_data.get("_attendance", []), "attendance_after": data.get("_attendance", [])}
             if module in ATTENDANCE_MODULES and values.attendance is not None else {}))
    await db.flush()
    return await detail(db, row, user)


@router.get("/registers")
async def registers(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    categories = (await uow.session.scalars(select(HseEquipmentCategory).order_by(HseEquipmentCategory.name))).all()
    fields = [dict(field, kind="select", options=[row.name for row in categories if row.active],
                   retired_options=[row.name for row in categories if not row.active])
              if field["key"] == "category" else field for field in REGISTERS["equipment"]["fields"]]
    return {"modules": {**REGISTERS, "equipment": dict(REGISTERS["equipment"], fields=fields)}, "can_write": user.roles == ["SAFETY_ENGINEER"]}


@router.get("/attendance/employees")
async def employees(search: Annotated[str, Query(min_length=2, max_length=100)],
                    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow)):
    rows = await uow.session.scalars(select(UserAccountModel).where(
        UserAccountModel.status == "ACTIVE", UserAccountModel.role.not_in(EXTERNAL_ROLES),
        or_(UserAccountModel.full_name.icontains(search, autoescape=True),
            UserAccountModel.employee_id.icontains(search, autoescape=True),
            UserAccountModel.username.icontains(search, autoescape=True)),
    ).order_by(UserAccountModel.full_name).limit(25))
    return [dict(id=row.id, name=row.full_name, reference=row.employee_id, username=row.username) for row in rows]


@router.get("/attendance/history")
async def participant_history(key: Annotated[str, Query(max_length=115)], user: CurrentUser = Depends(_write),
                              uow: UnitOfWork = Depends(get_uow)):
    rows = await uow.session.scalars(select(HseRecord).where(
        HseRecord.module.in_(ATTENDANCE_MODULES),
    ).order_by(HseRecord.event_date.desc(), HseRecord.created_at.desc()))
    return [dict(summary(row, ist_today()), attendance_status=item["status"]) for row in rows
            for item in row.data.get("_attendance", []) if item["key"] == key]


@router.get("/records/{record_id}/attendance.xlsx")
async def attendance_export(record_id: UUID, user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow)):
    row = await read_record(uow.session, record_id)
    if row.module not in ATTENDANCE_MODULES:
        raise HTTPException(404, "Attendance record not found")
    entries = [[row.number, row.event_date, item["name"], item["reference"] or item["employee_id"] or "",
                item["status"], item["assessment"]] for item in row.data.get("_attendance", [])]
    if not entries:
        entries = [[row.number, row.event_date, name, "", "Legacy entry", ""]
                   for name in row.data.get("participants", "").splitlines() if name.strip()]
    return spreadsheet(excel_report(["Session", "Date", "Name", "Reference", "Attendance", "Assessment"], entries),
                       f"{row.number}-attendance")


@router.get("/equipment-qr")
async def equipment_qr(payload: Annotated[str, Query(max_length=100)], user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    match = HseRecord.number == payload.strip().upper()
    if payload.startswith(QR_PREFIX):
        try:
            match = HseRecord.id == UUID(payload[len(QR_PREFIX):])
        except ValueError as exc:
            raise HTTPException(404, "HSE equipment QR not found") from exc
    row = await uow.session.scalar(select(HseRecord).where(HseRecord.module == "equipment", match))
    if row is None:
        raise HTTPException(404, "HSE equipment QR not found")
    return await detail(uow.session, row, user)


@router.get("/registers/{module}")
async def register_list(module: str, search: Annotated[str, Query(max_length=180)] = "", status: str = "", start: date | None = None,
                        end: date | None = None, location: str = "", category: str = "", severity: str = "", classification: str = "",
                        plant: str = "", area: str = "", company: str = "",
                        offset: Annotated[int, Query(ge=0)] = 0,
                        user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    definition(module)
    restricted_search = module == "incidents" and user.roles == ["HEAD_ADMIN"]
    records = await filtered_records(uow.session, module, start, end, status, location,
                                     "" if restricted_search else search)
    records = [restricted_summary(item, user) for item in records if visible_sop(item["record"], user, ist_today())]
    if restricted_search and search:
        records = [item for item in records if any(search.casefold() in item[key].casefold() for key in ("number", "location"))]
    records = [item for item in records if all(
        not value or str(item["record"].data.get(key, "")).casefold() == value.strip().casefold()
        for key, value in (("category", category), ("severity", severity), ("classification", classification),
                           ("plant", plant), ("area", area), ("company", company))
    )]
    counts = Counter(row["status"] for row in records)
    kpis = dict(counts)
    if module in STATES:
        for state in definition(module)["statuses"]:
            kpis.setdefault(state, 0)
        kpis["Overdue"] = sum(item["status"] != "Closed" and item["record"].data.get("target_date", "9999-12-31") < ist_today().isoformat() for item in records)
        if module == "incidents":
            kpis["Open"] = len(records) - kpis["Closed"]
    if module in ATTENDANCE_MODULES:
        for label, value in attendance_metrics(records, module).items():
            kpis[label] = value
    if module == "hours":
        kpis["Total person-hours"] = float(sum(Decimal(item["record"].data["total_hours"]) for item in records))
    attention = []
    if module == "inspections":
        latest = latest_completed_inspections(await filtered_records(uow.session, module, None, None, "", ""))
        attention = [
            public(item) for item in records
            if item["id"] in latest and item["status"] in ("Expiring Soon", "Expired", "Failed")
        ][:12]
    return {"items": [public(item) for item in records[offset:offset+15]], "total": len(records),
            "kpis": kpis, "attention": attention}


@router.post("/registers/{module}", status_code=201)
async def create(module: str, request: Request, payload: Annotated[str, Form(max_length=PAYLOAD_LIMIT)], purpose: Annotated[str, Form()] = "",
                 files: Annotated[list[UploadFile] | None, File()] = None,
                 user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow)):
    return await write_record(module, request, user, uow.session, payload, files, purpose)


@router.get("/records/{record_id}")
async def get_detail(record_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    return await detail(uow.session, await read_record(uow.session, record_id), user)


@router.patch("/records/{record_id}")
async def edit(record_id: UUID, request: Request, payload: Annotated[str, Form(max_length=PAYLOAD_LIMIT)], purpose: Annotated[str, Form()] = "",
               files: Annotated[list[UploadFile] | None, File()] = None,
               user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow)):
    row = await read_record(uow.session, record_id)
    if row.module == "sops":
        await read_record(uow.session, row.related_id or row.id, "sops", lock=True)
    row = await read_record(uow.session, record_id, lock=True)
    await uow.session.refresh(row)
    return await write_record(row.module, request, user, uow.session, payload, files, purpose, row)


@router.post("/records/{record_id}/transition")
async def transition(record_id: UUID, request: Request, body: TransitionInput, user: CurrentUser = Depends(_write),
                     uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    row = await read_record(db, record_id)
    if row.module == "sops":
        root = row.related_id or row.id
        await read_record(db, root, "sops", lock=True)
    row = await read_record(db, record_id, lock=True)
    await db.refresh(row)
    previous = row.status
    data = row.data.copy()
    if row.module == "equipment":
        if EQUIPMENT_STATES.get(previous) != body.status:
            raise HTTPException(409, "Only active or inactive equipment can use this action")
    elif row.module == "sops":
        returning = body.status == "Draft" and next_sop_status(row, user) == "Approved"
        if returning and not body.remarks.strip():
            raise HTTPException(422, "Enter the correction required")
        if not returning and next_sop_status(row, user) != body.status:
            raise HTTPException(403, "This SOP transition requires the appropriate independent review or publication authority")
        pdf = await db.scalar(select(HseAttachment.id).where(HseAttachment.record_id == row.id, HseAttachment.purpose == "sop").limit(1))
        if not pdf:
            raise HTTPException(422, "Upload the SOP PDF before publishing")
        if body.status == "Under Review":
            data["_submitted_by"] = user.username
        if body.status == "Approved":
            if not body.remarks.strip():
                raise HTTPException(422, "Record the approval remarks")
            data["_approval"] = dict(reviewer=user.username, at=datetime.now(timezone.utc).isoformat(), remarks=body.remarks.strip())
        if body.status == "Published":
            if row.event_date > ist_today():
                raise HTTPException(422, "Publish on or after the effective date")
            data["_approval"] = dict(data.get("_approval", {}), publisher=user.username,
                                     published_at=datetime.now(timezone.utc).isoformat())
            older = (await db.scalars(select(HseRecord).where(HseRecord.id != row.id,
                (HseRecord.id == root) | (HseRecord.related_id == root), HseRecord.status == "Published"))).all()
            for item in older:
                item.status = "Superseded"
                item.updated_at = datetime.now(timezone.utc)
                audit(request, db, user, item, "HSE_SOP_SUPERSEDED", 200, "Published")
    else:
        current = visible_status(row, ist_today())
        target = LEGACY_STATES.get(row.module, {}).get(body.status, body.status)
        returning = current == "Pending Verification" and target == ("Corrective Action" if row.module == "incidents" else "In Progress")
        if not returning and STATES.get(row.module, {}).get(current) != target:
            raise HTTPException(409, "That status transition is unavailable")
        body.status = target
        if target in ("Assigned", "Corrective Action") and not (data.get("responsible") or data.get("_assignee_id")):
            raise HTTPException(422, "Assign a responsible person or department before continuing")
        if target == "Pending Verification" and not data.get("corrective_action"):
            raise HTTPException(422, "Record corrective action first")
        if target == "Pending Verification":
            evidence = await evidence_ids(db, row.id)
            if not set(evidence).difference(data.get("_previous_evidence", [])):
                raise HTTPException(422, "Upload corrective-action evidence before requesting verification")
            data["_completed_on"] = ist_today().isoformat()
        if target == "Closed":
            note = body.remarks.strip()
            if not note:
                raise HTTPException(422, "Verification remarks are required")
            if not data.get("corrective_action") or not await db.scalar(select(HseAttachment.id).where(
                HseAttachment.record_id == row.id, HseAttachment.purpose == "closure").limit(1)):
                raise HTTPException(422, "Record corrective action and upload closure evidence")
            data["closure_remarks"] = note
            row.closed_at = datetime.now(timezone.utc)
            data["_verification"] = dict(by=user.username, at=row.closed_at.isoformat(), remarks=note)
        elif previous == "Closed" or returning:
            if not body.remarks.strip():
                raise HTTPException(422, "Enter a reason for reopening or returning the action")
            data["reopen_reason"] = body.remarks.strip()
            data.pop("_verification", None)
            data.pop("_completed_on", None)
            data["_previous_evidence"] = await evidence_ids(db, row.id)
            row.closed_at = None
    row.data, row.status, row.updated_at = data, body.status, datetime.now(timezone.utc)
    audit(request, db, user, row, "HSE_RECORD_TRANSITION", 200, previous,
          **({"remarks": body.remarks.strip()} if row.module in (*STATES, "sops") else {}))
    await db.flush()
    return await detail(db, row, user)


async def evidence_ids(db, record_id):
    ids = await db.scalars(select(HseAttachment.id).where(
        HseAttachment.record_id == record_id, HseAttachment.purpose == "closure"))
    return [str(item) for item in ids]


async def permit_sops(db, user, references):
    if not isinstance(references, list) or not references:
        return []
    rows = await db.scalars(select(HseRecord).where(
        HseRecord.module == "sops", HseRecord.status == "Published", HseRecord.event_date <= ist_today(),
        HseRecord.number.in_([ref for ref in references if isinstance(ref, str)][:20]),
    ))
    return [dict(summary(row, ist_today()), revision=row.data.get("version")) for row in rows
            if visible_sop(row, user, ist_today())]


def assignee_session(user: CurrentUser = Depends(get_current_user)):
    if not user.staff_account_id or not user.session_id or set(user.roles) & {
        "SYSTEM_ADMIN", "HEAD_ADMIN", "SUPPLIER", "SUPPLIER_ADMIN", "SUPPLIER_USER",
    }:
        raise HTTPException(403, "An authorized staff session is required")
    return user


def assigned_query(user):
    return select(HseRecord).where(HseRecord.module.in_(tuple(STATES)),
                                   HseRecord.data["_assignee_id"].as_string() == user.staff_account_id)


@router.get("/assigned-actions")
async def my_actions(user: CurrentUser = Depends(assignee_session), uow: UnitOfWork = Depends(get_uow)):
    rows = await uow.session.scalars(assigned_query(user).order_by(HseRecord.updated_at.desc()))
    return [dict(id=row.id, number=row.number, module=row.module, status=visible_status(row, ist_today()),
                 target_date=row.data.get("target_date"),
                 instructions=row.data.get("assignee_instructions"))
            for row in rows]


@router.post("/assigned-actions/{record_id}/evidence")
async def submit_evidence(record_id: UUID, request: Request,
                          correction: Annotated[str, Form(min_length=1, max_length=4000)],
                          files: Annotated[list[UploadFile], File()],
                          user: CurrentUser = Depends(assignee_session), uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    row = await db.scalar(assigned_query(user).where(HseRecord.id == record_id).with_for_update())
    if not row:
        raise HTTPException(404, "Assigned action not found")
    previous = visible_status(row, ist_today())
    if previous not in ("Assigned", "In Progress", "Corrective Action"):
        raise HTTPException(409, "This action is not accepting evidence")
    if not files or not correction.strip():
        raise HTTPException(422, "Enter the corrective action and attach evidence")
    if previous == "Assigned":
        row.status = "In Progress"
        audit(request, db, user, row, "HSE_RECORD_TRANSITION", 200, previous)
        previous = row.status
    await save_files(db, row, files, "closure")
    row.data = dict(row.data, corrective_action=correction.strip(), _completed_on=ist_today().isoformat())
    row.status, row.updated_at = "Pending Verification", datetime.now(timezone.utc)
    audit(request, db, user, row, "HSE_RECORD_TRANSITION", 200, previous, corrective_action=correction.strip())
    return dict(id=row.id, number=row.number, status=row.status)


@router.get("/records/{record_id}/files/{file_id}")
async def download(record_id: UUID, file_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    row = await read_record(uow.session, record_id)
    if not visible_sop(row, user, ist_today()):
        raise HTTPException(404, "HSE record not found")
    if row.module in ATTENDANCE_MODULES and user.roles == ["HEAD_ADMIN"]:
        raise HTTPException(403, "Training and toolbox attachments can contain participant information")
    if row.module == "incidents" and user.roles == ["HEAD_ADMIN"]:
        raise HTTPException(403, "Incident files are restricted to Safety Engineers")
    file = await uow.session.scalar(select(HseAttachment).options(undefer(HseAttachment.content)).where(
        HseAttachment.record_id == record_id, HseAttachment.id == file_id))
    if not file:
        raise HTTPException(404, "Attachment not found")
    return Response(file.content, media_type=file.media_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.name, safe='')}",
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


class MasterDataInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: MasterKind
    name: str = Field(min_length=1, max_length=120)
    parent: str = Field(default="", max_length=120)


def master_audit(request, db, user, row, action, code):
    request.state.audit_written = True
    db.add(SystemAuditLogModel(actor_username=user.username, actor_employee_id=user.subject,
        actor_roles=",".join(user.roles), module="HSE", action=action, request_path=request.url.path,
        target_reference=row.name, status_code=code, result="SUCCESS", details={"kind": row.kind, "parent": row.parent}))


@router.get("/master-data")
async def master_data(user: CurrentUser = Depends(checklist_reader), uow: UnitOfWork = Depends(get_uow)):
    rows = await uow.session.scalars(select(HseMasterData).where(HseMasterData.active).order_by(HseMasterData.name))
    result = {kind: [] for kind in get_args(MasterKind)}
    for row in rows:
        result[row.kind].append(dict(id=row.id, name=row.name, parent=row.parent))
    return result


@router.post("/master-data", status_code=201)
async def add_master_data(body: MasterDataInput, request: Request, user: CurrentUser = Depends(_write),
                          uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    name = " ".join(body.name.split())
    parent = body.parent if body.kind == "area" else ""
    if body.kind == "area" and not await db.scalar(select(HseMasterData.id).where(
        HseMasterData.kind == "zone", HseMasterData.name == parent, HseMasterData.active)):
        raise HTTPException(422, "Select the zone this area belongs to")
    row = await db.scalar(select(HseMasterData).where(
        HseMasterData.kind == body.kind, HseMasterData.parent == parent, HseMasterData.name_key == name.casefold()))
    if row and row.active:
        raise HTTPException(409, "That entry already exists")
    if row:
        row.active = True
    else:
        row = HseMasterData(kind=body.kind, name=name, name_key=name.casefold(), parent=parent, created_by=user.username)
        db.add(row)
    master_audit(request, db, user, row, "HSE_MASTER_DATA_ADDED", 201)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "That entry already exists") from exc
    return dict(id=row.id, name=row.name, parent=row.parent)


@router.delete("/master-data/{entry_id}", status_code=204)
async def remove_master_data(entry_id: UUID, request: Request, user: CurrentUser = Depends(_write),
                             uow: UnitOfWork = Depends(get_uow)):
    """Hide the entry from new permits. Saved permits keep the name they recorded."""
    row = await uow.session.get(HseMasterData, entry_id)
    if row is None or not row.active:
        raise HTTPException(404, "Entry not found")
    if row.kind == "zone" and await uow.session.scalar(select(HseMasterData.id).where(
        HseMasterData.kind == "area", HseMasterData.parent == row.name, HseMasterData.active).limit(1)):
        raise HTTPException(409, "Remove the areas in this zone first")
    row.active = False
    master_audit(request, uow.session, user, row, "HSE_MASTER_DATA_REMOVED", 204)


class CategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(pattern=r"^[A-Za-z0-9]{2,6}$")


class CategoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    code: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]{2,6}$")
    active: bool | None = None


def _category_admin(user: CurrentUser = Depends(_read)) -> CurrentUser:
    if user.roles != ["HEAD_ADMIN"]:
        raise HTTPException(403, "Only a Head Admin can change equipment categories")
    return user


async def used_categories(db):
    """Names on equipment and codes in issued tracking IDs, including equipment moved to another category."""
    names = await db.scalars(select(HseRecord.data["category"].as_string()).where(HseRecord.module == "equipment").distinct())
    codes = await db.scalars(select(HseEquipmentCounter.category))
    return set(names) | set(codes)


def category_public(row, used):
    return dict(id=row.id, name=row.name, code=row.code, active=row.active, in_use=row.name in used or row.code in used)


async def save_category(request, db, user, row, action, code, **changes):
    request.state.audit_written = True
    db.add(SystemAuditLogModel(actor_username=user.username, actor_employee_id=user.subject,
        actor_roles=",".join(user.roles), module="HSE", action=action, request_path=request.url.path,
        target_reference=row.code, status_code=code, result="SUCCESS",
        details={"name": row.name, "code": row.code, "active": row.active, **changes}))
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Another category already has that name or code") from exc


async def lock_category(db, category_id):
    row = await db.scalar(select(HseEquipmentCategory).where(HseEquipmentCategory.id == category_id).with_for_update())
    if row is None:
        raise HTTPException(404, "Equipment category not found")
    return category_public(row, await used_categories(db)), row


@router.get("/equipment-categories")
async def equipment_categories(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    used = await used_categories(uow.session)
    rows = await uow.session.scalars(select(HseEquipmentCategory).order_by(HseEquipmentCategory.name))
    return [category_public(row, used) for row in rows]


@router.post("/equipment-categories", status_code=201)
async def add_equipment_category(body: CategoryInput, request: Request, user: CurrentUser = Depends(_category_admin),
                                 uow: UnitOfWork = Depends(get_uow)):
    name = " ".join(body.name.split())
    row = HseEquipmentCategory(name=name, name_key=name.casefold(), code=body.code.upper(), active=True, created_by=user.username)
    uow.session.add(row)
    await save_category(request, uow.session, user, row, "HSE_EQUIPMENT_CATEGORY_ADDED", 201)
    return category_public(row, await used_categories(uow.session))


@router.patch("/equipment-categories/{category_id}")
async def change_equipment_category(category_id: UUID, body: CategoryChange, request: Request,
                                    user: CurrentUser = Depends(_category_admin), uow: UnitOfWork = Depends(get_uow)):
    before, row = await lock_category(uow.session, category_id)
    name = " ".join(body.name.split()) if body.name else row.name
    code = body.code.upper() if body.code else row.code
    if before["in_use"] and (name, code) != (row.name, row.code):
        raise HTTPException(409, "Equipment uses this category, so its name and code are fixed. You can deactivate it")
    row.name, row.name_key, row.code = name, name.casefold(), code
    if body.active is not None:
        row.active = body.active
    await save_category(request, uow.session, user, row, "HSE_EQUIPMENT_CATEGORY_CHANGED", 200,
                        before={key: before[key] for key in ("name", "code", "active")})
    return category_public(row, await used_categories(uow.session))


@router.delete("/equipment-categories/{category_id}", status_code=204)
async def delete_equipment_category(category_id: UUID, request: Request, user: CurrentUser = Depends(_category_admin),
                                    uow: UnitOfWork = Depends(get_uow)):
    before, row = await lock_category(uow.session, category_id)
    if before["in_use"]:
        raise HTTPException(409, "Equipment uses this category. Deactivate it instead")
    await uow.session.delete(row)
    await save_category(request, uow.session, user, row, "HSE_EQUIPMENT_CATEGORY_DELETED", 204)


def published_sop_files(user):
    query = select(HseAttachment).join(HseRecord, HseRecord.id == HseAttachment.record_id).where(
        HseRecord.module == "sops", HseRecord.status == "Published", HseRecord.event_date <= ist_today(),
        HseAttachment.purpose == "sop")
    if user.roles != ["SAFETY_ENGINEER"]:
        query = query.where(func.coalesce(HseRecord.data["access"].as_string(), "") != "Confidential")
    return query


@router.get("/site-documents")
async def site_documents(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    return {"count": await uow.session.scalar(select(func.count()).select_from(published_sop_files(user).subquery()))}


@router.get("/site-documents.zip")
async def download_site_documents(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    db = uow.session
    query = published_sop_files(user)
    if await db.scalar(select(func.count()).select_from(query.subquery())) > 100:
        raise HTTPException(422, "Download SOPs individually from SOP Management when there are more than 100")
    rows = (await db.execute(query.options(undefer(HseAttachment.content)).add_columns(HseRecord.number))).all()
    if not rows:
        raise HTTPException(404, "No published site documents")
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for file, number in rows:
            archive.writestr(f"{number}-{file.name}", file.content)
    return Response(output.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="hse-site-documents.zip"', "Cache-Control": "private, no-store"})


def public(item):
    return {key: value for key, value in item.items() if key != "record"}


async def filtered_records(db, module, start, end, status, location, search="", *, permits=True):
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date")
    today = ist_today()
    items = []
    if module != "permits":
        query = select(HseRecord)
        if module:
            query = query.where(HseRecord.module == module)
        if start:
            query = query.where(HseRecord.event_date >= start)
        if end:
            query = query.where(HseRecord.event_date <= end)
        if location:
            query = query.where(HseRecord.location.icontains(location, autoescape=True))
        if search:
            fields = [HseRecord.number, HseRecord.title, HseRecord.location]
            if module in ATTENDANCE_MODULES:
                fields.append(HseRecord.data["trainer"].as_string())
            query = query.where(or_(*(field.icontains(search, autoescape=True) for field in fields)))
        for row in (await db.scalars(query)).all():
            items.append(dict(summary(row, today), record=row))
    if permits and module in (None, "permits"):
        for row in (await db.scalars(select(WorkPermit))).all():
            day = in_ist(row.starts_at).date()
            if (start and day < start) or (end and day > end) or location.casefold() not in row.location.casefold():
                continue
            items.append(dict(id=row.id, module="permits", number=row.number, title=row.template_name, location=row.location,
                event_date=day, status=permit_status(row, datetime.now(timezone.utc)), updated_at=row.created_at, record=row))
    return sorted((item for item in items if not status or item["status"] == status
                   or (module == "permits" and status == "Pending review" and item["status"] in
                       ("Submitted", "Under Review", "Pending Approval"))
                   or (module == "near-misses" and status == "Open cases" and item["status"] != "Closed")
                   or (module == "training" and status == "Upcoming" and item["status"] in ("Planned", "Scheduled")
                       and item["event_date"] >= today)),
                  key=lambda item: (item["event_date"], item["number"]), reverse=True)


def latest_completed_inspections(items):
    latest = {}
    for item in items:
        row = item["record"]
        # Report rows also include work permits, which have no register module.
        if not isinstance(row, HseRecord) or row.module != "inspections" or row.data["result"] == "Pending":
            continue
        key = (row.related_id, row.title.casefold())
        current = latest.get(key)
        if current is None or (row.event_date, row.created_at, row.number) > (
            current.event_date, current.created_at, current.number
        ):
            latest[key] = row
    return {row.id for row in latest.values()}


def attendance_metrics(items, module):
    rows = [item["record"] for item in items if item["module"] == module
            and (item["status"] == "Completed" or module == "toolbox" and item["status"] == "Recorded")]
    present = set()
    total = minutes = 0
    legacy = False
    for row in rows:
        data = row.data
        fallback = (data.get("employees", 0) + data.get("contractors", 0)
                    if module == "training" else data.get("attendees", 0))
        if "_attendance" not in data:
            total += fallback
            legacy |= fallback > 0
            continue
        entries = [item for item in data["_attendance"] if item["status"] == "Present"]
        total += len(entries)
        present.update(item["key"] for item in entries)
        minutes += len(entries) * data.get("duration", 0)
    result = {"Attendance": total, "Distinct participants": None if legacy else len(present)}
    if module == "training":
        result["Training person-hours"] = None if legacy else round(minutes / 60, 2)
    return result


def report_attention(item, current_inspections, today):
    module, state, row = item["module"], item["status"], item["record"]
    if module in STATES and state != "Closed" and row.data.get("target_date", "9999-12-31") < today.isoformat():
        return "Closure overdue"
    if module in STATES and state != "Closed" and row.data.get("severity") in ("High", "Critical"):
        return f"{row.data['severity']} severity case open"
    if module == "inspections" and row.id in current_inspections and state in ("Expiring Soon", "Expired", "Failed"):
        return state
    if module == "permits":
        if state in ("Pending Approval", "Expired"):
            return state
        if state in ("Submitted", "Under Review"):
            return "Permit awaiting review"
        if state in ("Active", "Authorized Issue", "Suspended") and 0 <= (in_ist(row.ends_at).date() - today).days <= 1:
            return "Permit approaching expiry"
    if module == "sops" and state == "Under Review":
        return "SOP awaiting review"
    if module == "sops" and state == "Published" and row.event_date <= today:
        review = date.fromisoformat(row.data["review_date"])
        if review <= today + timedelta(days=30):
            return "SOP review overdue" if review < today else "SOP review approaching"
    return None


def alert_level(module, reason):
    """Rank an attention reason. An expired certificate is unsafe to use; an expired permit has simply ended."""
    if reason in ("Closure overdue", "Failed") or reason.endswith("severity case open") or (
        reason == "Expired" and module == "inspections"
    ):
        return "critical"
    if reason in ("Permit awaiting review", "Pending Approval", "SOP awaiting review", "SOP review approaching"):
        return "review"
    return "warning"


def alert_due(item):
    row = item["record"]
    if item["module"] == "permits":
        return in_ist(row.ends_at).date().isoformat()
    key = {"inspections": "expiry_date", "sops": "review_date"}.get(item["module"], "target_date")
    return row.data.get(key)


def report_metrics(items, closures):
    overall = defaultdict(int)
    monthly = defaultdict(lambda: defaultdict(int))
    permits_by_type = defaultdict(lambda: defaultdict(int))
    hours_rows = []
    attention = []
    today = ist_today()
    current_inspections = latest_completed_inspections(items)
    for event in closures:
        monthly[in_ist(event).strftime("%Y-%m")]["observation-closures"] += 1
    for item in items:
        module, status, day, row = item["module"], item["status"], item["event_date"], item["record"]
        overall[module] += 1
        overall[f"{module}:{status}"] += 1
        month = day.strftime("%Y-%m")
        monthly[month][module] += 1
        if module == "permits":
            permits_by_type[row.template_name][status] += 1
        reason = report_attention(item, current_inspections, today)
        if reason:
            attention.append(dict(public(item), reason=reason, level=alert_level(module, reason), due=alert_due(item)))
            if reason == "Closure overdue":
                overall[f"{module}:Overdue"] += 1
            if reason == "Permit approaching expiry":
                overall["permits:Expiring soon"] += 1
            if module == "sops":
                overall[f"sops:{reason}"] += 1
        if module == "inspections" and (row.id in current_inspections or status == "Inspection Pending"):
            overall[f"current-inspections:{status}"] += 1
        if module == "hours":
            amount = Decimal(row.data["total_hours"])
            hours_rows.append((day, amount))
            monthly[month]["person-hours"] += amount
        if module == "training":
            if status == "Completed":
                overall["employee-attendance"] += row.data.get("employees", 0)
            if status in ("Planned", "Scheduled") and day >= today:
                overall["training:Upcoming"] += 1
        if module == "incidents":
            overall[f"incident-class:{row.data.get('classification', 'Unclassified')}"] += 1
    for module in ATTENDANCE_MODULES:
        for label, value in attendance_metrics(items, module).items():
            overall[f"{module}:{label}"] = value
    overall["person-hours"] = float(sum(amount for _, amount in hours_rows))
    overall["person-hours:today"] = float(sum(amount for day, amount in hours_rows if day == today))
    overall["person-hours:month"] = float(sum(amount for day, amount in hours_rows if (day.year, day.month) == (today.year, today.month)))
    overall["incident-free-hours"] = None
    attention.sort(key=lambda item: (("critical", "warning", "review").index(item["level"]), item["due"] or "9999"))
    by_module = defaultdict(lambda: dict(critical=0, warning=0, review=0))
    for item in attention:
        by_module[item["module"]][item["level"]] += 1
    alert_counts = {level: sum(counts[level] for counts in by_module.values()) for level in ("critical", "warning", "review")}
    return {"alert_counts": alert_counts, "alerts_by_module": dict(by_module),
            "permits_by_type": {name: dict(counts) for name, counts in sorted(permits_by_type.items())},
            "metrics": dict(overall), "trend": [dict(month=month, **{key: float(value) for key, value in counts.items()})
             for month, counts in sorted(monthly.items())], "attention": attention[:50],
             "incident_free_from": None, "inspection_reminder_days": max(reminder_days())}


def spreadsheet(content, filename):
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Cache-Control": "private, no-store",
                             "Content-Disposition": f'attachment; filename="{filename}.xlsx"'})


@router.get("/reports")
async def report(module: str | None = None, start: date | None = None, end: date | None = None, status: str = "",
                 location: str = "", plant: str = "", area: str = "", category: str = "", company: str = "",
                 attention: str = "",
                 offset: Annotated[int, Query(ge=0)] = 0, export: bool = False,
                 format: Literal["csv", "pdf", "xlsx"] = "csv", snapshot: bool = False,
                 user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    # Work permits are run by the site, so the Safety Engineer's reports leave them out.
    permits = user.roles != ["SAFETY_ENGINEER"]
    if module == "permits" and not permits:
        raise HTTPException(403, "Work permits are managed by the Site Engineers and the Site Manager")
    if module and module != "permits":
        definition(module)
    def scope(items):
        result = []
        for item in items:
            row = item["record"]
            if item["module"] != "permits" and not visible_sop(row, user, ist_today()):
                continue
            values = {"plant": row.plant, "area": row.area, "category": row.template_name, "company": row.contractor_company} if (
                item["module"] == "permits"
            ) else row.data
            if all(not value or str(values.get(key) or "").casefold() == value.strip().casefold()
                   for key, value in (("plant", plant), ("area", area), ("category", category), ("company", company))):
                result.append(restricted_summary(item, user))
        return result

    items = scope(await filtered_records(uow.session, module, start, end, status, location, permits=permits))
    if attention:
        latest = latest_completed_inspections(scope(await filtered_records(uow.session, "inspections", None, None, "", location)))
        items = [item for item in items if report_attention(item, latest, ist_today()) == attention
                 or (attention == "Current valid certificate" and item["id"] in latest and item["status"] == "Valid")]
    if export:
        if len(items) > 5000:
            raise HTTPException(422, "Use a narrower date range to export up to 5,000 records")
        columns = ["number", "module", "title", "location", "event_date", "status"]
        fields = [
            field["key"] for field in REGISTERS.get(module or "", {}).get("fields", ())
            if not field["sensitive"] and field["kind"] not in ("textarea", "people")
            and not (module in ATTENDANCE_MODULES and field["key"] in ("trainer", "assessment"))
        ]
        if module == "hours":
            fields.append("total_hours")
        rows = [[str(item[key]) for key in columns] + [str(item["record"].data.get(field, "")) for field in fields] for item in items]
        if format == "xlsx":
            return spreadsheet(excel_report(columns + fields, rows), "hse-report")
        if format == "pdf":
            # Keep the PDF readable on paper. The spreadsheet carries additional module columns.
            title = "General HSE Report" if not module else f"{REGISTERS.get(module, {}).get('label', 'Work Permits')} Report"
            criteria = " · ".join(f"{key}: {value}" for key, value in
                                  dict(start=start, end=end, status=status, location=location, plant=plant, area=area,
                                       category=category, company=company).items() if value)
            return Response(pdf_report(title, columns, [row[:len(columns)] for row in rows], criteria),
                            media_type="application/pdf", headers={"Cache-Control": "private, no-store",
                            "Content-Disposition": 'inline; filename="hse-report.pdf"'})
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(columns + fields)
        writer.writerows(["'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
                          for value in row] for row in rows)
        return Response("\ufeff" + output.getvalue(), media_type="text/csv", headers={
            "Cache-Control": "private, no-store", "Content-Disposition": "attachment; filename=hse-report.csv",
        })
    closures = []
    if module in (None, "observations"):
        references = select(HseRecord.number).where(HseRecord.module == "observations")
        if location:
            references = references.where(HseRecord.location.icontains(location, autoescape=True))
        query = select(SystemAuditLogModel.occurred_at).where(
            SystemAuditLogModel.module == "HSE", SystemAuditLogModel.action == "HSE_RECORD_TRANSITION",
            SystemAuditLogModel.target_reference.in_(references), SystemAuditLogModel.details["status"].as_string() == "Closed",
        )
        if start:
            query = query.where(SystemAuditLogModel.occurred_at >= datetime.combine(start, time.min, tzinfo=IST))
        if end and end < date.max:
            query = query.where(SystemAuditLogModel.occurred_at < datetime.combine(end + timedelta(days=1), time.min, tzinfo=IST))
        closures = (await uow.session.scalars(query)).all()
    recent = sorted(items, key=lambda item: in_ist(item["updated_at"]), reverse=True)
    from app.common.persistence.models import NotificationModel
    from app.modules.hse.reminders import OVERDUE_ACTION_TYPE, REMINDER_TYPE

    inspection_reminders = (await uow.session.scalars(select(NotificationModel).where(
        NotificationModel.notification_type == REMINDER_TYPE, NotificationModel.user_role == user.roles[0],
    ).order_by(NotificationModel.created_at.desc()).limit(10))).all()
    action_reminders = (await uow.session.scalars(select(NotificationModel).where(
        NotificationModel.notification_type == OVERDUE_ACTION_TYPE, NotificationModel.user_role == user.roles[0],
    ).order_by(NotificationModel.created_at.desc()).limit(10))).all()
    # A permit notice names its one recipient in the payload.
    permit_notices = (await uow.session.scalars(select(NotificationModel).where(
        NotificationModel.notification_type == PERMIT_NOTICE,
        NotificationModel.payload_json == dumps({"recipient": user.staff_account_id}),
    ).order_by(NotificationModel.created_at.desc()).limit(10))).all()
    current = report_metrics(scope(await filtered_records(uow.session, module, None, None, "", location, permits=permits)), []) if snapshot else {}
    return dict(report_metrics(items, closures), snapshot=current, total=len(items), items=[public(item) for item in items[offset:offset+15]],
                recent=[public(item) for item in recent[:6]],
                permit_notices=[dict(id=row.id, message=f"{row.title}. {row.message}", link=row.link) for row in permit_notices],
                inspection_reminders=[dict(id=row.id, message=row.message, link=row.link) for row in inspection_reminders],
                overdue_action_reminders=[dict(id=row.id, message=row.message, link=row.link) for row in action_reminders])
