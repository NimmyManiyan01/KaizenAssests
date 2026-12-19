"""HSE work permit API. A permit can only be issued when its checklist has been approved for real work."""

from datetime import datetime, timedelta, timezone
from json import dumps, loads
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.orm import undefer

from app.common.persistence.models import NotificationModel
from app.database.session import UnitOfWork, get_uow
from app.modules.admin.infrastructure.persistence.models import SystemAuditLogModel
from app.modules.gate.application.asn_attachments import MAX_BYTES, attachment_format
from app.modules.hse.models import PermitImage, PermitTemplate, WorkPermit, WorkPermitHistory
from app.modules.hse.phase3 import PERMIT_APPROVE, PERMIT_ISSUE, TEMPLATE_APPROVE, granted_ids, hse_grant
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel
from app.security.dependencies import CurrentUser, get_current_user
from app.security.system_admin_scope import HSE_API

router = APIRouter(prefix=HSE_API, tags=["HSE"])
Status = Literal["Draft", "Submitted", "Under Review", "Approved", "Authorized Issue", "Active", "Completion Review", "Closed", "Returned for Correction", "Rejected", "Suspended", "Expired", "Cancelled", "Pending Approval"]
Action = Literal["review", "submit", "approve", "authorize", "reject", "activate", "suspend", "resume", "close", "return", "completion_review", "cancel"]
EXPIRING = ("Submitted", "Under Review", "Pending Approval", "Approved", "Authorized Issue", "Active", "Completion Review", "Suspended")
ALLOWED_TRANSITIONS = {
    "Draft": {"submit": "Submitted", "cancel": "Cancelled"},
    "Submitted": {"review": "Under Review", "reject": "Rejected", "return": "Returned for Correction"},
    "Pending Approval": {"approve": "Approved", "reject": "Rejected"},
    "Under Review": {"approve": "Approved", "reject": "Rejected", "return": "Returned for Correction"},
    "Returned for Correction": {"submit": "Submitted", "cancel": "Cancelled"},
    "Approved": {"authorize": "Authorized Issue"},
    "Authorized Issue": {"activate": "Active"},
    "Active": {"suspend": "Suspended", "completion_review": "Completion Review"},
    "Suspended": {"resume": "Active", "completion_review": "Completion Review", "cancel": "Cancelled"},
    "Completion Review": {"close": "Closed"},
}
MAX_PERMIT_DURATION = timedelta(hours=9)
START_GRACE = timedelta(minutes=5)  # Time to finish the form after choosing "now".
WINDOW_RULE = "Permits can be live for no longer than 9 hours"
MAX_IMAGES = 5
PERMIT_NOTICE = "HSE_PERMIT"
REVIEW_ACTIONS = {"review", "approve", "reject", "return"}
# Permit-specific answers live beside the checklist answers, outside the check IDs.
FIELD_VALUES = "_fields"
OWNER_ACTIONS = {"edit", "submit", "cancel"}
ISSUE_ACTIONS = {"authorize", "activate", "resume"}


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
    responses: dict[str, dict | Literal["Yes", "No", "N/A"]] = Field(default_factory=dict, max_length=100)
    requester_name: str | None = Field(default=None, max_length=180)
    requester_designation: str | None = Field(default=None, max_length=180)
    contractor_company: str | None = Field(default=None, max_length=180)
    supervisor_name: str | None = Field(default=None, max_length=180)
    plant: str | None = Field(default=None, max_length=120)
    area: str | None = Field(default=None, max_length=120)
    zone: str | None = Field(default=None, max_length=120)
    work_location: str | None = Field(default=None, max_length=180)
    project_reference: str | None = Field(default=None, max_length=120)
    risk_assessment_reference: str | None = Field(default=None, max_length=180)
    associated_equipment: str | None = Field(default=None, max_length=4000)
    required_ppe: str | None = Field(default=None, max_length=4000)
    supporting_files: list[str] = Field(default_factory=list, max_length=20)
    actioner_id: UUID | None = None
    high_risk_activity: str | None = Field(default=None, max_length=180)
    additional_controls: str | None = Field(default=None, max_length=4000)
    requester_declaration: bool = False
    field_values: dict[str, Annotated[str, Field(max_length=500)]] = Field(default_factory=dict, max_length=20)

    @model_validator(mode="after")
    def validate_window(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("End date and time must be after the start.")
        if self.ends_at - self.starts_at > MAX_PERMIT_DURATION:
            raise ValueError(WINDOW_RULE)
        if self.starts_at < datetime.now(timezone.utc) - START_GRACE:
            raise ValueError("The permit cannot start earlier than now.")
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


def _action_denial(permit, user, action):
    if user.roles != ["SAFETY_ENGINEER"]:
        return "Only Safety Engineers can change permits"
    creator = str(permit.created_by_id) == user.staff_account_id
    if action in OWNER_ACTIONS and not creator:
        return "Only the permit creator may perform this action"
    if action in REVIEW_ACTIONS:
        if creator:
            return "A different Safety Engineer must review this permit"
        if not hse_grant(user, PERMIT_APPROVE):
            return "Explicit permit approval permission is required"
    if action in ISSUE_ACTIONS:
        if not hse_grant(user, PERMIT_ISSUE):
            return "Explicit permit issue permission is required"
        if creator:
            return "A different Safety Engineer must issue this permit"
        # Unset counts as demo: only an approved checklist releases a permit.
        if permit.demo_only is not False:
            return "DEMO ONLY permits cannot be issued, activated, or resumed"
    return None


def _available_actions(permit, user, now):
    state = _status(permit, now)
    actions = list(ALLOWED_TRANSITIONS.get(state, {}))
    if state in {"Draft", "Returned for Correction"}:
        actions.insert(0, "edit")
    return [action for action in actions if not _action_denial(permit, user, action)]


def _serialize(permit, user, now, *, detail=False):
    data = {
        key: getattr(permit, key) for key in (
            "id", "number", "permit_type", "template_name", "location", "responsible_person",
            "worker_count", "created_by", "approved_by", "attachment_name", "actioner_name",
        )
    }
    data.update({key: _utc(getattr(permit, key)) for key in ("starts_at", "ends_at", "created_at")})
    data.update(status=_status(permit, now), actions=_available_actions(permit, user, now), demo_only=permit.demo_only is not False,
                template_version=permit.template_version)
    if detail:
        data.update(description=permit.description, remarks=permit.remarks, checks=permit.checks,
                    responses={key: value for key, value in permit.responses.items() if key != FIELD_VALUES},
                    field_values=permit.responses.get(FIELD_VALUES, []), decision_note=permit.decision_note,
                    requester_name=permit.requester_name, requester_designation=permit.requester_designation,
                    contractor_company=permit.contractor_company, supervisor_name=permit.supervisor_name,
                    plant=permit.plant, area=permit.area, zone=permit.zone, project_reference=permit.project_reference,
                    risk_assessment_reference=permit.risk_assessment_reference,
                    associated_equipment=permit.associated_equipment, required_ppe=permit.required_ppe,
                    actioner_id=permit.actioner_id, high_risk_activity=permit.high_risk_activity,
                    additional_controls=permit.additional_controls,
                    requester_declaration=permit.requester_declaration,
                    requester_signed_by=permit.requester_signed_by,
                    requester_signed_at=permit.requester_signed_at and _utc(permit.requester_signed_at), history=[])
    return data


def _audit(request, uow, user, permit, action, status_code, previous=None):
    request.state.audit_written = True
    uow.session.add(SystemAuditLogModel(
        actor_username=user.username, actor_employee_id=user.subject, actor_roles="SAFETY_ENGINEER",
        module="HSE", action=action.upper(), request_path=request.url.path,
        target_reference=permit.number, status_code=status_code, result="SUCCESS",
        details={"previous_status": previous, "status": permit.status, "demo_only": permit.demo_only is not False},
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


def _valid_image(upload, content):
    name = upload.filename or ""
    media = attachment_format(name)
    if (not media or not media[1].startswith("image/") or len(name) > 256
            or any(ord(char) < 32 or char in "/\\" for char in name)):
        raise HTTPException(422, "Photographs and signatures must be PNG or JPEG files")
    if len(content) > MAX_BYTES or not content.startswith(media[0]):
        raise HTTPException(422, "Each image must match its type and be 2 MB or smaller")
    return name, media[1]


async def _save_images(uow, permit, images, signature):
    """Site photographs accumulate up to the limit. A new signature replaces the old one."""
    db = uow.session
    if images:
        existing = await db.scalar(select(func.count()).select_from(PermitImage).where(
            PermitImage.permit_id == permit.id, PermitImage.purpose == "site"))
        if existing + len(images) > MAX_IMAGES:
            raise HTTPException(422, f"A permit can hold up to {MAX_IMAGES} photographs")
    uploads = [(item, "site") for item in images or ()]
    if signature:
        uploads.append((signature, "signature"))
    for upload, purpose in uploads:
        content = await upload.read(MAX_BYTES + 1)
        name, media_type = _valid_image(upload, content)
        if purpose == "signature":
            await db.execute(delete(PermitImage).where(
                PermitImage.permit_id == permit.id, PermitImage.purpose == purpose))
        db.add(PermitImage(permit_id=permit.id, purpose=purpose, name=name, media_type=media_type, content=content))
    await db.flush()


REQUIRED = {
    "actioner_id": "Actioner", "contractor_company": "Issued to (Contractor Name)", "location": "Work Location",
    "zone": "Zone", "area": "Area", "associated_equipment": "Equipment used",
    "required_ppe": "Job specific PPE required", "supervisor_name": "Name of Competent Supervisor",
    "requester_name": "Requester Name", "requester_designation": "Requester Title",
}


def _answer(permit, check_id):
    value = permit.responses.get(check_id)
    return value.get("answer") if isinstance(value, dict) else value


async def _check_submission(uow, permit, now):
    """A draft may be incomplete. A submitted permit may not."""
    if _utc(permit.starts_at) < now - START_GRACE:
        raise HTTPException(422, "The permit cannot start earlier than now. Update the start time.")
    if _utc(permit.ends_at) - _utc(permit.starts_at) > MAX_PERMIT_DURATION:
        raise HTTPException(422, WINDOW_RULE)
    missing = [label for field, label in REQUIRED.items() if not getattr(permit, field)]
    template = await uow.session.get(PermitTemplate, permit.permit_type)
    if template and template.version == permit.template_version:
        given = {item["id"] for item in permit.responses.get(FIELD_VALUES, []) if item["value"]}
        missing += [item["label"] for item in (template.field_schema or {}).get("fields", [])
                    if item.get("required") and item["id"] not in given]
    purposes = set(await uow.session.scalars(select(PermitImage.purpose).where(PermitImage.permit_id == permit.id)))
    missing += [label for key, label in (("site", "Image of the work area"), ("signature", "Requester signature"))
                if key not in purposes]
    if missing:
        raise HTTPException(422, "Complete the required fields: " + ", ".join(missing))
    if any(check.get("required") and not _answer(permit, check["id"]) for check in permit.checks):
        raise HTTPException(422, "Answer every checklist item with Yes, No or N/A")


def _notify(uow, permit, recipient_id, title, message):
    """Address a notice to one person through the existing notification table."""
    if recipient_id:
        uow.session.add(NotificationModel(
            user_role="SAFETY_ENGINEER", title=title, message=message, notification_type=PERMIT_NOTICE,
            link=f"/hse?tab=permits&reference={permit.number}", payload_json=dumps({"recipient": str(recipient_id)}),
        ))


def _approver_query():
    """Active Safety Engineers holding the configured permit approval authority."""
    ids = granted_ids(PERMIT_APPROVE)
    accounts = []
    for value in ids:
        try:
            accounts.append(UUID(value))
        except ValueError:
            continue
    return select(UserAccountModel).where(
        UserAccountModel.status == "ACTIVE", UserAccountModel.role == "SAFETY_ENGINEER",
        or_(UserAccountModel.employee_id.in_(ids), UserAccountModel.id.in_(accounts)),
    )


async def _apply_form(uow, permit, permit_json, attachment):
    try:
        values = PermitInput.model_validate(loads(permit_json))
    except ValidationError as exc:
        raise HTTPException(422, "; ".join(error["msg"] for error in exc.errors())) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid permit form") from exc

    template = await uow.session.get(PermitTemplate, values.permit_type)
    if template is None:
        raise HTTPException(422, "Select a valid permit type")
    if permit.permit_type != values.permit_type or not permit.checks:
        permit.template_name, permit.checks, permit.template_version = template.name, template.checks, template.version
    if values.responses.keys() - {check["id"] for check in permit.checks}:
        raise HTTPException(422, "Responses must belong to the selected checklist")
    for check_id, answer in values.responses.items():
        if isinstance(answer, str):
            response, justification = answer, ""
        else:
            response, justification = answer.get("answer"), answer.get("na_justification", "")
        if response not in {"Yes", "No", "N/A"}:
            raise HTTPException(422, "Checklist responses must be Yes, No, or N/A")
        if response == "N/A" and not str(justification).strip():
            raise HTTPException(422, f"Provide a Not Applicable justification for checklist item {check_id}")
    labels = {entry["id"]: entry["label"] for entry in (template.field_schema or {}).get("fields", [])}
    if values.field_values.keys() - labels.keys():
        raise HTTPException(422, "Permit-specific fields must belong to the selected permit type")
    if values.actioner_id and values.actioner_id != permit.actioner_id:
        if values.actioner_id == permit.created_by_id:
            raise HTTPException(422, "Select a different person to action your permit")
        actioner = await uow.session.scalar(_approver_query().where(UserAccountModel.id == values.actioner_id))
        if actioner is None:
            raise HTTPException(422, "Select an active Safety Engineer with permit approval authority")
        permit.actioner_name = actioner.full_name
    elif not values.actioner_id:
        permit.actioner_name = None
    for field, value in values.model_dump(exclude={"field_values"}).items():
        setattr(permit, field, value)
    # Only the approved checklist version a permit carries can release it from DEMO ONLY.
    permit.demo_only = template.demo_only or template.version != permit.template_version
    permit.responses = {**permit.responses, FIELD_VALUES: [
        {"id": key, "label": label, "value": values.field_values[key]}
        for key, label in labels.items() if values.field_values.get(key)
    ]}
    if values.requester_declaration:
        permit.requester_signed_by = permit.created_by
        permit.requester_signed_at = datetime.now(timezone.utc)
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
    return [{"code": row.code, "name": row.name, "checks": row.checks, "version": row.version,
             "field_schema": {key: value for key, value in row.field_schema.items() if key != "sop_references"},
             "demo_only": row.demo_only, "approved_by": row.approved_by,
             "can_approve": row.demo_only and row.version >= 2 and hse_grant(user, TEMPLATE_APPROVE)} for row in rows]


@router.post("/templates/{code}/approve")
async def approve_template(
    request: Request, code: str, version: Annotated[int, Query(ge=1)],
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    """Release one checklist version for real work. Permits already submitted stay DEMO ONLY."""
    if not hse_grant(user, TEMPLATE_APPROVE):
        raise HTTPException(403, "Explicit checklist approval permission is required")
    template = await uow.session.scalar(select(PermitTemplate).where(PermitTemplate.code == code).with_for_update())
    if template is None:
        raise HTTPException(404, "Permit checklist not found")
    # Version 1 holds demonstration questions and can never be released.
    if not template.demo_only or template.version != version or version < 2:
        raise HTTPException(409, "This checklist version is not awaiting approval")
    template.demo_only, template.approved_by, template.approved_at = False, user.username, datetime.now(timezone.utc)
    request.state.audit_written = True
    uow.session.add(SystemAuditLogModel(
        actor_username=user.username, actor_employee_id=user.subject, actor_roles="SAFETY_ENGINEER", module="HSE",
        action="APPROVE_PERMIT_CHECKLIST", request_path=request.url.path, target_reference=code,
        status_code=200, result="SUCCESS", details={"version": version},
    ))
    return {"code": code, "version": version, "demo_only": False, "approved_by": user.username}


@router.get("/permits/actioners")
async def actioners(user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    rows = await uow.session.scalars(_approver_query().where(
        UserAccountModel.id != UUID(user.staff_account_id)).order_by(UserAccountModel.full_name))
    return [{"id": row.id, "name": row.full_name, "reference": row.employee_id} for row in rows]


def _effective_status(now):
    return case((WorkPermit.status.in_(EXPIRING) & (WorkPermit.ends_at <= now), "Expired"), else_=WorkPermit.status)


@router.get("/permits")
async def list_permits(
    search: Annotated[str, Query(max_length=180)] = "",
    status: Status | None = None,
    permit_type: Annotated[str | None, Query(max_length=32)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow),
):
    now = datetime.now(timezone.utc)
    effective = _effective_status(now)
    counts = dict((await uow.session.execute(select(effective, func.count()).group_by(effective))).all())
    query = select(WorkPermit)
    if search.strip():
        query = query.where(or_(*(field.icontains(search.strip(), autoescape=True) for field in (
            WorkPermit.number, WorkPermit.location, WorkPermit.description, WorkPermit.responsible_person,
            WorkPermit.template_name, WorkPermit.contractor_company,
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
    images: Annotated[list[UploadFile] | None, File()] = None, signature: Annotated[UploadFile | None, File()] = None,
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    now = datetime.now(timezone.utc)
    permit_id = uuid4()
    record = WorkPermit(id=permit_id, number=f"WP-{now.year}-{permit_id.hex[:10].upper()}",
                        status="Draft", created_by_id=UUID(user.staff_account_id), created_by=user.username, created_at=now)
    await _apply_form(uow, record, permit, attachment)
    uow.session.add(record)
    _audit(request, uow, user, record, "create", 201)
    await uow.session.flush()
    await _save_images(uow, record, images, signature)
    return await _detail(uow, record, user, now)


@router.get("/permits/{permit_id}")
async def permit_detail(permit_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    record = await _permit(uow, permit_id)
    result = await _detail(uow, record, user, datetime.now(timezone.utc))
    if record.associated_equipment:
        from app.modules.hse.phase2 import equipment_certifications

        result["equipment_certifications"] = await equipment_certifications(uow.session, record.associated_equipment)
    template = await uow.session.get(PermitTemplate, record.permit_type)
    if template and template.version == record.template_version and template.field_schema.get("sop_references"):
        from app.modules.hse.phase2 import permit_sops

        result["applicable_sops"] = await permit_sops(uow.session, user, template.field_schema["sop_references"])
    return result


async def _detail(uow, record, user, now):
    result = _serialize(record, user, now, detail=True)
    result["images"] = [{"id": row.id, "name": row.name, "purpose": row.purpose} for row in (await uow.session.scalars(
        select(PermitImage).where(PermitImage.permit_id == record.id).order_by(PermitImage.created_at, PermitImage.id)
    )).all()]
    result["history"] = [
        {"from_status": row.from_status, "to_status": row.to_status, "action": row.action,
         "actor": row.actor, "note": row.note, "created_at": _utc(row.created_at)}
        for row in (await uow.session.scalars(
            select(WorkPermitHistory).where(WorkPermitHistory.permit_id == record.id)
            .order_by(WorkPermitHistory.created_at, WorkPermitHistory.id)
        )).all()
    ]
    return result


@router.patch("/permits/{permit_id}")
async def edit_permit(
    request: Request, permit_id: UUID, permit: Annotated[str, Form()],
    attachment: Annotated[UploadFile | None, File()] = None,
    images: Annotated[list[UploadFile] | None, File()] = None, signature: Annotated[UploadFile | None, File()] = None,
    user: CurrentUser = Depends(_write), uow: UnitOfWork = Depends(get_uow),
):
    record = await _permit(uow, permit_id, lock=True)
    now = datetime.now(timezone.utc)
    if "edit" not in _available_actions(record, user, now):
        raise HTTPException(403, "Only the creator may edit a draft or returned permit")
    await _apply_form(uow, record, permit, attachment)
    _audit(request, uow, user, record, "edit", 200, record.status)
    await _save_images(uow, record, images, signature)
    return await _detail(uow, record, user, now)


@router.get("/permits/{permit_id}/images/{image_id}")
async def download_image(permit_id: UUID, image_id: UUID, user: CurrentUser = Depends(_read), uow: UnitOfWork = Depends(get_uow)):
    image = await uow.session.scalar(select(PermitImage).options(undefer(PermitImage.content)).where(
        PermitImage.id == image_id, PermitImage.permit_id == permit_id))
    if image is None:
        raise HTTPException(404, "Permit image not found")
    return Response(image.content, media_type=image.media_type, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(image.name, safe='')}",
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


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
    denial = _action_denial(record, user, payload.action)
    if denial:
        raise HTTPException(403, denial)
    target = ALLOWED_TRANSITIONS.get(_status(record, now), {}).get(payload.action)
    if target is None:
        raise HTTPException(409, "This action is unavailable for the current permit status or validity period")
    if payload.action in {"submit", "review", "approve"}:
        if _utc(record.ends_at) <= now:
            raise HTTPException(422, "Update the validity period before proceeding")
        if not record.requester_declaration and payload.action == "submit":
            raise HTTPException(422, "Requester declaration and authenticated sign-off are required")
        if any(check["mandatory"] and (record.responses.get(check["id"]) != "Yes" if isinstance(record.responses.get(check["id"]), str) else record.responses.get(check["id"], {}).get("answer") != "Yes") for check in record.checks):
            raise HTTPException(422, "Resolve all mandatory checklist items with Yes before proceeding")
        if payload.action == "submit":
            await _check_submission(uow, record, now)
    if payload.action in {"reject", "suspend", "return", "cancel"} and not payload.note:
        raise HTTPException(422, "Enter a reason")
    previous = record.status
    record.status = target
    if payload.action == "approve":
        record.approved_by = user.username
    if payload.note:
        record.decision_note = payload.note
    uow.session.add(WorkPermitHistory(permit_id=record.id, from_status=previous, to_status=record.status,
                                      action=payload.action, actor=user.username, note=payload.note or None))
    _audit(request, uow, user, record, payload.action, 200, previous)
    if payload.action == "submit":
        _notify(uow, record, record.actioner_id, "Work permit awaiting your action",
                f"{record.number} ({record.template_name}) was submitted by {user.username}.")
    elif str(record.created_by_id) != user.staff_account_id:
        _notify(uow, record, record.created_by_id, f"Work permit {target.lower()}",
                f"{record.number} is now {target}." + (f" {payload.note}" if payload.note else ""))
    await uow.session.flush()
    return await _detail(uow, record, user, now)
