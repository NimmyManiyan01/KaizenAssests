"""Authenticated HSE registers, files and operational summaries."""
import csv
import io
import os
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from app.common.business_time import IST, ist_today, in_ist
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.gate.application.asn_attachments import MAX_BYTES, attachment_format
from app.modules.hse.models import HseAttachment, HseRecord, WorkPermit
from app.modules.hse.registers import REGISTERS, validate_data
from app.modules.hse.router import _read, _write, _status as permit_status
from app.security.dependencies import CurrentUser

router = APIRouter(prefix="/api/v1/hse", tags=["HSE"])
STATES = {
    "observations": {"Open": "Assigned", "Assigned": "In Progress", "In Progress": "Verification", "Verification": "Closed", "Closed": "Open"},
    "incidents": {"Reported": "Investigating", "Investigating": "Corrective Action", "Corrective Action": "Closed", "Closed": "Investigating"},
    "near-misses": {"Reported": "Investigating", "Investigating": "Corrective Action", "Corrective Action": "Closed", "Closed": "Investigating"},
}
QR_PREFIX = "WAREHUB:HSE:EQUIPMENT:"
REMINDER_DAYS = 30


class RecordInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="", max_length=180)
    location: str = Field(default="", max_length=180)
    event_date: date
    status: str = ""
    data: dict = Field(default_factory=dict)
    related_id: UUID | None = None


class TransitionInput(BaseModel):
    status: str
    remarks: str = Field(default="", max_length=4000)


def definition(module):
    if module not in REGISTERS:
        raise HTTPException(404, "HSE register not found")
    return REGISTERS[module]


def visible_status(row, today):
    if row.module != "inspections":
        return row.status
    if row.data["result"] != "Passed":
        return "Failed" if row.data["result"] == "Failed" else "Pending Inspection"
    expiry = date.fromisoformat(row.data["expiry_date"])
    return "Expired" if expiry < today else "Expiring Soon" if (expiry - today).days <= REMINDER_DAYS else "Valid"


def summary(row, today):
    return dict(id=row.id, module=row.module, number=row.number, title=row.title, location=row.location,
                event_date=row.event_date, status=visible_status(row, today), related_id=row.related_id,
                created_by=row.created_by, updated_at=row.updated_at)


async def read_record(db, record_id, module=None, *, lock=False):
    query = select(HseRecord).where(HseRecord.id == record_id)
    if module:
        query = query.where(HseRecord.module == module)
    record = await db.scalar(query.with_for_update() if lock else query)
    if record is None:
        raise HTTPException(404, "HSE record not found")
    return record


async def detail(db, row, user):
    sensitive = row.module == "incidents" and user.roles == ["HEAD_ADMIN"]
    data = row.data.copy()
    if sensitive:
        data = {key: value for key, value in data.items() if key in ("classification", "severity", "time")}
    result = dict(summary(row, ist_today()), data=data, sensitive_restricted=sensitive, attachments=[], history=[])
    if not sensitive:
        attachments = (await db.scalars(select(HseAttachment).where(HseAttachment.record_id == row.id))).all()
        result["attachments"] = [dict(id=file.id, name=file.name, media_type=file.media_type, purpose=file.purpose) for file in attachments]
    if row.module == "equipment":
        result["qr"] = QR_PREFIX + str(row.id)
        query = select(HseRecord).where(HseRecord.module == "inspections", HseRecord.related_id == row.id)
        result["history"] = [summary(item, ist_today()) for item in (await db.scalars(query.order_by(HseRecord.event_date.desc()))).all()]
    elif row.module == "sops":
        root = row.related_id or row.id
        query = select(HseRecord).where(HseRecord.module == "sops", (HseRecord.id == root) | (HseRecord.related_id == root))
        result["history"] = [dict(summary(item, ist_today()), version=item.data["version"]) for item in
                             (await db.scalars(query.order_by(HseRecord.created_at.desc()))).all()]
    return result


def audit(request, db, user, row, action, code, previous=None):
    request.state.audit_written = True
    db.add(SystemAuditLogModel(actor_username=user.username, actor_employee_id=user.subject,
        actor_roles="SAFETY_ENGINEER", module="HSE", action=action, request_path=request.url.path,
        target_reference=row.number, status_code=code, result="SUCCESS",
        details={"register": row.module, "previous_status": previous, "status": row.status}))


async def save_files(db, row, files, purpose):
    if not files:
        return
    if purpose not in REGISTERS[row.module]["files"] or len(files) > 5:
        raise HTTPException(422, "Select a supported attachment category and upload up to five files")
    existing = await db.scalar(select(func.count()).select_from(HseAttachment).where(HseAttachment.record_id == row.id))
    if existing + len(files) > 20:
        raise HTTPException(422, "A record can hold up to 20 attachments")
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
    data = validate_data(module, values.data)
    editing = row is not None
    if editing and row.status in ("Closed", "Published", "Superseded"):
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
        if data["result"] != "Pending" and not all(data.get(key) for key in ("agency", "inspector", "certificate_number")):
            raise HTTPException(422, "Completed inspections require agency, inspector and certificate number")
        if data["result"] == "Passed" and not expiry:
            raise HTTPException(422, "A passed inspection requires a validity expiry date")
        if expiry and date.fromisoformat(expiry) < values.event_date:
            raise HTTPException(422, "Expiry cannot precede the inspection date")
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
    if module == "hours":
        data["total_hours"] = str(Decimal(data["regular_hours"]) + Decimal(data["overtime_hours"]))
    previous = row.status if editing else None
    status = (values.status or previous or spec["statuses"][0]) if module in ("equipment", "training") else previous or spec["statuses"][0]
    if status not in spec["statuses"]:
        raise HTTPException(422, "Select a valid status")
    if not editing:
        record_id = uuid4()
        row = HseRecord(id=record_id, number=f"{spec['prefix']}-{record_id.hex[:16].upper()}",
                        module=module, created_by=user.username)
        db.add(row)
    row.title, row.location, row.event_date = values.title or location, location, values.event_date
    row.data, row.status, row.related_id = data, status, related_id
    if module == "hours":
        row.scope_key = f"{values.event_date.isoformat()}:{' '.join(location.casefold().split())}"
    row.updated_at = datetime.now(timezone.utc)
    try:
        await db.flush()
    except IntegrityError as exc:
        if module == "hours":
            raise HTTPException(409, "A working-hours record already exists for this date and area") from exc
        raise
    await save_files(db, row, files, purpose)
    audit(request, db, user, row, "HSE_RECORD_EDITED" if editing else "HSE_RECORD_CREATED", 200 if editing else 201, previous)
    await db.flush()
    return await detail(db, row, user)


@router.get("/registers")
async def registers(user: CurrentUser = Depends(_read)):
    return {"modules": REGISTERS, "can_write": user.roles == ["SAFETY_ENGINEER"]}


@router.get("/equipment-qr")
async def equipment_qr(payload: Annotated[str, Query(max_length=100)], user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    try:
        if not payload.startswith(QR_PREFIX):
            raise ValueError
        record_id = UUID(payload[len(QR_PREFIX):])
        if payload != QR_PREFIX + str(record_id):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(404, "HSE equipment QR not found") from exc
    return await detail(uow.session, await read_record(uow.session, record_id, "equipment"), user)


@router.get("/registers/{module}")
async def register_list(module: str, search: Annotated[str, Query(max_length=180)] = "", status: str = "", start: date | None = None,
                        end: date | None = None, location: str = "", offset: Annotated[int, Query(ge=0)] = 0,
                        user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    definition(module)
    records = await filtered_records(uow.session, module, start, end, status, location, search)
    counts = Counter(row["status"] for row in records)
    kpis = dict(counts)
    if module == "observations":
        kpis["Overdue"] = sum(item["status"] != "Closed" and item["record"].data.get("target_date", "9999-12-31") < ist_today().isoformat() for item in records)
    if module == "training":
        kpis["Participants"] = sum(item["record"].data["employees"] + item["record"].data["contractors"] for item in records if item["status"] == "Completed")
    if module == "toolbox":
        kpis["Attendees"] = sum(item["record"].data["attendees"] for item in records)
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
async def create(module: str, request: Request, payload: Annotated[str, Form(max_length=30000)], purpose: Annotated[str, Form()] = "",
                 files: Annotated[list[UploadFile] | None, File()] = None,
                 user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow)):
    return await write_record(module, request, user, uow.session, payload, files, purpose)


@router.get("/records/{record_id}")
async def get_detail(record_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    return await detail(uow.session, await read_record(uow.session, record_id), user)


@router.patch("/records/{record_id}")
async def edit(record_id: UUID, request: Request, payload: Annotated[str, Form(max_length=30000)], purpose: Annotated[str, Form()] = "",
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
    if row.module == "sops":
        if previous != "Draft" or body.status != "Published":
            raise HTTPException(409, "Only a draft SOP can be published")
        pdf = await db.scalar(select(HseAttachment.id).where(HseAttachment.record_id == row.id, HseAttachment.purpose == "sop").limit(1))
        if not pdf:
            raise HTTPException(422, "Upload the SOP PDF before publishing")
        older = (await db.scalars(select(HseRecord).where(HseRecord.id != row.id,
            (HseRecord.id == root) | (HseRecord.related_id == root), HseRecord.status == "Published"))).all()
        for item in older:
            item.status = "Superseded"
            item.updated_at = datetime.now(timezone.utc)
            audit(request, db, user, item, "HSE_SOP_SUPERSEDED", 200, "Published")
    else:
        if STATES.get(row.module, {}).get(previous) != body.status:
            raise HTTPException(409, "That status transition is unavailable")
        if body.status in ("Assigned", "Corrective Action") and not data.get("responsible"):
            raise HTTPException(422, "Assign a responsible person or department before continuing")
        if body.status in ("Verification", "Closed") and not data.get("corrective_action"):
            raise HTTPException(422, "Record corrective action first")
        if body.status == "Closed":
            note = body.remarks.strip() or data.get("closure_remarks")
            if not note:
                raise HTTPException(422, "Closure remarks are required")
            if row.module == "observations" and not await db.scalar(select(HseAttachment.id).where(
                HseAttachment.record_id == row.id, HseAttachment.purpose == "closure").limit(1)):
                raise HTTPException(422, "Upload closure evidence before closing this observation")
            data["closure_remarks"] = note
            row.closed_at = datetime.now(timezone.utc)
        elif previous == "Closed":
            if not body.remarks.strip():
                raise HTTPException(422, "Enter a reason for reopening")
            data["reopen_reason"] = body.remarks.strip()
            row.closed_at = None
    row.data, row.status, row.updated_at = data, body.status, datetime.now(timezone.utc)
    audit(request, db, user, row, "HSE_RECORD_TRANSITION", 200, previous)
    return await detail(db, row, user)


@router.get("/records/{record_id}/files/{file_id}")
async def download(record_id: UUID, file_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    row = await read_record(uow.session, record_id)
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


def public(item):
    return {key: value for key, value in item.items() if key != "record"}


async def filtered_records(db, module, start, end, status, location, search=""):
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
            query = query.where(or_(HseRecord.number.icontains(search, autoescape=True), HseRecord.title.icontains(search, autoescape=True),
                                    HseRecord.location.icontains(search, autoescape=True)))
        for row in (await db.scalars(query)).all():
            items.append(dict(summary(row, today), record=row))
    if module in (None, "permits"):
        for row in (await db.scalars(select(WorkPermit))).all():
            day = in_ist(row.starts_at).date()
            if (start and day < start) or (end and day > end) or location.casefold() not in row.location.casefold():
                continue
            items.append(dict(id=row.id, module="permits", number=row.number, title=row.template_name, location=row.location,
                event_date=day, status=permit_status(row, datetime.now(timezone.utc)), updated_at=row.created_at, record=row))
    return sorted((item for item in items if not status or item["status"] == status),
                  key=lambda item: (item["event_date"], item["number"]), reverse=True)


def latest_completed_inspections(items):
    latest = {}
    for item in items:
        row = item["record"]
        if row.module != "inspections" or row.data["result"] == "Pending":
            continue
        key = (row.related_id, row.title.casefold())
        current = latest.get(key)
        if current is None or (row.event_date, row.created_at, row.number) > (
            current.event_date, current.created_at, current.number
        ):
            latest[key] = row
    return {row.id for row in latest.values()}


def report_metrics(items, closures):
    overall = defaultdict(int)
    monthly = defaultdict(lambda: defaultdict(int))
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
        if module == "observations":
            if status != "Closed" and row.data.get("target_date", "9999-12-31") < today.isoformat():
                overall["observations:Overdue"] += 1
                attention.append(dict(public(item), reason="Closure overdue"))
        if module == "inspections" and status in ("Expiring Soon", "Expired", "Failed"):
            if row.id in current_inspections:
                attention.append(dict(public(item), reason=status))
        if module == "inspections" and (row.id in current_inspections or status == "Pending Inspection"):
            overall[f"current-inspections:{status}"] += 1
        if module == "permits" and status in ("Pending Approval", "Expired"):
            attention.append(dict(public(item), reason=status))
        if module == "hours":
            amount = Decimal(row.data["total_hours"])
            hours_rows.append((day, amount))
            monthly[month]["person-hours"] += amount
        if module == "training" and status == "Completed":
            overall["employee-attendance"] += row.data["employees"]
    overall["person-hours"] = float(sum(amount for _, amount in hours_rows))
    reset_value = os.getenv("HSE_INCIDENT_FREE_FROM")
    try:
        reset = date.fromisoformat(reset_value) if reset_value else None
    except ValueError:
        reset = None
    overall["incident-free-hours"] = float(sum(amount for day, amount in hours_rows if day >= reset)) if reset else None
    return {"metrics": dict(overall), "trend": [dict(month=month, **{key: float(value) for key, value in counts.items()})
             for month, counts in sorted(monthly.items())], "attention": attention[:12],
             "incident_free_from": reset, "inspection_reminder_days": REMINDER_DAYS}


@router.get("/reports")
async def report(module: str | None = None, start: date | None = None, end: date | None = None, status: str = "",
                 location: str = "", offset: Annotated[int, Query(ge=0)] = 0, export: bool = False,
                 user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    if module and module != "permits":
        definition(module)
    items = await filtered_records(uow.session, module, start, end, status, location)
    if export:
        output = io.StringIO()
        writer = csv.writer(output)
        columns = ["number", "module", "title", "location", "event_date", "status"]
        fields = [
            field["key"] for field in REGISTERS.get(module or "", {}).get("fields", ())
            if not field["sensitive"] and not (module == "incidents" and field["kind"] == "textarea")
        ]
        if module == "hours":
            fields.append("total_hours")
        writer.writerow(columns + fields)
        for item in items:
            values = [str(item[key]) for key in columns] + [str(item["record"].data.get(field, "")) for field in fields]
            writer.writerow(["'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value for value in values])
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
    return dict(report_metrics(items, closures), total=len(items), items=[public(item) for item in items[offset:offset+15]],
                recent=[public(item) for item in recent[:6]])
