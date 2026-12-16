"""Demo HSE work permit API. It does not authorize any operational work."""

from datetime import datetime, timezone
from json import loads
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import undefer

from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.gate.application.asn_attachments import MAX_BYTES, attachment_format
from app.modules.hse.models import PermitTemplate, WorkPermit
from app.security.dependencies import CurrentUser, get_current_user
from app.security.system_admin_scope import HSE_API

router = APIRouter(prefix=HSE_API, tags=["HSE"])
Status = Literal["Draft", "Pending Approval", "Approved", "Active", "Closed", "Rejected", "Suspended", "Expired"]
Action = Literal["submit", "approve", "reject", "activate", "suspend", "resume", "close"]
EXPIRING = ("Pending Approval", "Approved", "Active", "Suspended")
ACTION_STATUS = {
    "submit": "Pending Approval", "approve": "Approved", "reject": "Rejected",
    "activate": "Active", "suspend": "Suspended", "resume": "Active", "close": "Closed",
}


class PermitInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    permit_type: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=4000)
    location: str = Field(min_length=1, max_length=180)
    responsible_person: str = Field(min_length=1, max_length=180)
    worker_count: int = Field(ge=1, le=10000)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    remarks: str = Field(default="", max_length=4000)
    responses: dict[str, Literal["Yes", "No", "N/A"]] = Field(default_factory=dict, max_length=100)

    @model_validator(mode="after")
    def validate_window(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("End date and time must be after the start.")
        return self


class TransitionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Action
    note: str = Field(default="", max_length=2000)


def _read(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.roles not in (["SAFETY_ENGINEER"], ["HEAD_ADMIN"]) or not user.staff_account_id or not user.session_id:
        raise HTTPException(403, "HSE access requires a Safety Engineer or Head Admin session")
    return user


def _write(user: CurrentUser = Depends(_read)) -> CurrentUser:
    if user.roles != ["SAFETY_ENGINEER"]:
        raise HTTPException(403, "Head Admin has read-only HSE access")
    return user


def _utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _status(permit, now):
    if permit.status in EXPIRING and _utc(permit.ends_at) <= now:
        return "Expired"
    return permit.status


def _available_actions(permit, user, now):
    if user.roles != ["SAFETY_ENGINEER"]:
        return []
    creator = str(permit.created_by_id) == user.staff_account_id
    state = _status(permit, now)
    if state == "Draft":
        return ["edit", "submit"] if creator else []
    if state == "Pending Approval":
        return [] if creator else ["approve", "reject"]
    if state == "Approved":
        return ["activate"] if _utc(permit.starts_at) <= now else []
    if state == "Active":
        return ["suspend", "close"]
    if state == "Suspended":
        return ["close"] if creator else ["resume", "close"]
    return []


def _serialize(permit, user, now, *, detail=False):
    data = {
        key: getattr(permit, key) for key in (
            "id", "number", "permit_type", "template_name", "location", "responsible_person",
            "worker_count", "created_by", "approved_by", "attachment_name",
        )
    }
    data.update({key: _utc(getattr(permit, key)) for key in ("starts_at", "ends_at", "created_at")})
    data.update(status=_status(permit, now), actions=_available_actions(permit, user, now), demo_only=True)
    if detail:
        data.update(description=permit.description, remarks=permit.remarks, checks=permit.checks,
                    responses=permit.responses, decision_note=permit.decision_note)
    return data


def _audit(request, uow, user, permit, action, status_code, previous=None):
    request.state.audit_written = True
    uow.session.add(SystemAuditLogModel(
        actor_username=user.username, actor_employee_id=user.subject, actor_roles="SAFETY_ENGINEER",
        module="HSE", action=action.upper(), request_path=request.url.path,
        target_reference=permit.number, status_code=status_code, result="SUCCESS",
        details={"previous_status": previous, "status": permit.status, "demo_only": True},
    ))


async def _permit(uow, permit_id, *, lock=False, include_attachment=False):
    query = select(WorkPermit).where(WorkPermit.id == permit_id)
    if lock:
        query = query.with_for_update()
    if include_attachment:
        query = query.options(undefer(WorkPermit.attachment))
    permit = await uow.session.scalar(query)
    if permit is None:
        raise HTTPException(404, "Work permit not found")
    return permit


async def _apply_form(uow, permit, permit_json, attachment):
    try:
        values = PermitInput.model_validate(loads(permit_json))
    except ValidationError as exc:
        raise HTTPException(422, "; ".join(error["msg"] for error in exc.errors())) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid permit form") from exc

    if permit.permit_type != values.permit_type:
        template = await uow.session.get(PermitTemplate, values.permit_type)
        if template is None:
            raise HTTPException(422, "Select a valid permit type")
        permit.template_name, permit.checks = template.name, template.checks
    if values.responses.keys() - {check["id"] for check in permit.checks}:
        raise HTTPException(422, "Responses must belong to the selected checklist")
    for field, value in values.model_dump().items():
        setattr(permit, field, value)
    if attachment is not None:
        name = attachment.filename or ""
        media = attachment_format(name)
        if not media or len(name) > 256 or any(ord(char) < 32 or char in "/\\" for char in name):
            raise HTTPException(422, "Upload a PDF, PNG, or JPEG with a valid filename")
        content = await attachment.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES or not content.startswith(media[0]):
            raise HTTPException(422, "The file must match its type and be 2 MB or smaller")
        permit.attachment_name, permit.attachment = name, content


@router.get("/templates")
async def templates(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    rows = (await uow.session.scalars(select(PermitTemplate).order_by(PermitTemplate.name))).all()
    return [{"code": row.code, "name": row.name, "checks": row.checks, "demo_only": True} for row in rows]


@router.get("/permits")
async def list_permits(
    search: Annotated[str, Query(max_length=180)] = "",
    status: Status | None = None,
    permit_type: Annotated[str | None, Query(max_length=32)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow),
):
    now = datetime.now(timezone.utc)
    effective = case(
        (WorkPermit.status.in_(EXPIRING) & (WorkPermit.ends_at <= now), "Expired"),
        else_=WorkPermit.status,
    )
    counts = dict((await uow.session.execute(select(effective, func.count()).group_by(effective))).all())
    query = select(WorkPermit)
    if search.strip():
        query = query.where(or_(*(field.icontains(search.strip(), autoescape=True) for field in (
            WorkPermit.number, WorkPermit.location, WorkPermit.description, WorkPermit.responsible_person,
        ))))
    if status:
        query = query.where(effective == status)
    if permit_type:
        query = query.where(WorkPermit.permit_type == permit_type)
    total = await uow.session.scalar(select(func.count()).select_from(query.subquery()))
    permits = (await uow.session.scalars(
        query.order_by(WorkPermit.created_at.desc(), WorkPermit.id).offset(offset).limit(15)
    )).all()
    return {"items": [_serialize(row, user, now) for row in permits], "total": total,
            "counts": counts, "can_write": user.roles == ["SAFETY_ENGINEER"]}


@router.post("/permits", status_code=201)
async def create_permit(
    request: Request, permit: Annotated[str, Form()], attachment: Annotated[UploadFile | None, File()] = None,
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    now = datetime.now(timezone.utc)
    permit_id = uuid4()
    record = WorkPermit(id=permit_id, number=f"DEMO-{now.year}-{permit_id.hex[:16].upper()}",
                        status="Draft", created_by_id=UUID(user.staff_account_id), created_by=user.username, created_at=now)
    await _apply_form(uow, record, permit, attachment)
    uow.session.add(record)
    _audit(request, uow, user, record, "create", 201)
    await uow.session.flush()
    return _serialize(record, user, now, detail=True)


@router.get("/permits/{permit_id}")
async def permit_detail(permit_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    return _serialize(await _permit(uow, permit_id), user, datetime.now(timezone.utc), detail=True)


@router.patch("/permits/{permit_id}")
async def edit_permit(
    request: Request, permit_id: UUID, permit: Annotated[str, Form()],
    attachment: Annotated[UploadFile | None, File()] = None,
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    record = await _permit(uow, permit_id, lock=True)
    now = datetime.now(timezone.utc)
    if "edit" not in _available_actions(record, user, now):
        raise HTTPException(403, "Only the creator may edit a draft permit")
    await _apply_form(uow, record, permit, attachment)
    _audit(request, uow, user, record, "edit", 200, "Draft")
    await uow.session.flush()
    return _serialize(record, user, now, detail=True)


@router.get("/permits/{permit_id}/attachment")
async def download_attachment(permit_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    record = await _permit(uow, permit_id, include_attachment=True)
    if not record.attachment_name or not record.attachment:
        raise HTTPException(404, "No attachment on this permit")
    return Response(record.attachment, media_type=attachment_format(record.attachment_name)[1], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(record.attachment_name, safe='')}",
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post("/permits/{permit_id}/transition")
async def transition_permit(
    request: Request, permit_id: UUID, payload: TransitionInput,
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    record = await _permit(uow, permit_id, lock=True)
    now = datetime.now(timezone.utc)
    if payload.action in {"approve", "reject", "resume"} and str(record.created_by_id) == user.staff_account_id:
        raise HTTPException(403, "A different Safety Engineer must review this permit")
    if payload.action not in _available_actions(record, user, now):
        raise HTTPException(409, "This action is unavailable for the current permit status or validity period")
    if payload.action in {"submit", "approve", "resume"}:
        if _utc(record.ends_at) <= now:
            raise HTTPException(422, "Update the validity period before proceeding")
        if any(check["mandatory"] and record.responses.get(check["id"]) != "Yes" for check in record.checks):
            raise HTTPException(422, "Resolve all mandatory checklist items with Yes before proceeding")
    if payload.action in {"reject", "suspend"} and not payload.note:
        raise HTTPException(422, "Enter a reason")
    previous = record.status
    record.status = ACTION_STATUS[payload.action]
    if payload.action == "approve":
        record.approved_by = user.username
    if payload.note:
        record.decision_note = payload.note
    _audit(request, uow, user, record, payload.action, 200, previous)
    await uow.session.flush()
    return _serialize(record, user, now, detail=True)
