"""Attendance validation and controlled SOP access for the existing HSE registers."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.config.settings import get_settings
from app.modules.warehouse.infrastructure.persistence.models import UserAccountModel

ATTENDANCE_MODULES = ("training", "toolbox")
EXTERNAL_ROLES = ("SUPPLIER", "SUPPLIER_ADMIN", "SUPPLIER_USER")
SOP_PUBLICATION = "hse:sop:publish"
SOP_REVIEW = "hse:sop:review"
PERMIT_APPROVE = "hse:permit:approve"
PERMIT_ISSUE = "hse:permit:issue"
TEMPLATE_APPROVE = "hse:template:approve"
GRANT_SETTINGS = {
    SOP_PUBLICATION: "hse_sop_publisher_ids",
    SOP_REVIEW: "hse_sop_reviewer_ids",
    PERMIT_APPROVE: "hse_permit_approver_ids",
    PERMIT_ISSUE: "hse_permit_issuer_ids",
    TEMPLATE_APPROVE: "hse_template_approver_ids",
}


class Participant(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    employee_id: UUID | None = None
    reference: str = Field(default="", max_length=100)
    name: str = Field(default="", max_length=180)
    status: Literal["Present", "Absent", "Excused"] = "Present"
    assessment: str = Field(default="", max_length=180)


async def attendance(db, entries, previous=()):
    ids = {entry.employee_id for entry in entries if entry.employee_id}
    employees = {}
    if ids:
        rows = await db.scalars(select(UserAccountModel).where(
            UserAccountModel.id.in_(ids), UserAccountModel.status == "ACTIVE",
            UserAccountModel.role.not_in(EXTERNAL_ROLES),
        ))
        employees = {row.id: row for row in rows}
    historical = {item["key"]: item for item in previous}
    results = {}
    for entry in entries:
        if entry.employee_id:
            key = f"staff:{entry.employee_id}"
            employee = employees.get(entry.employee_id)
            if employee is None and key not in historical:
                raise HTTPException(422, "Select an existing active employee")
            name = employee.full_name if employee else historical[key]["name"]
            reference = ""
        else:
            if not entry.name or not entry.reference:
                raise HTTPException(422, "Enter a name and stable worker reference for each external participant")
            reference = entry.reference
            key = f"external:{reference.casefold()}"
            name = entry.name
        if key in results:
            raise HTTPException(422, "Duplicate participant in this session")
        results[key] = dict(key=key, name=name, reference=reference, status=entry.status,
                            employee_id=str(entry.employee_id) if entry.employee_id else None, assessment=entry.assessment)
    return list(results.values())


def granted_ids(grant):
    return {value.strip() for value in getattr(get_settings(), GRANT_SETTINGS[grant]).split(",") if value.strip()}


def hse_grant(user, grant):
    configured = granted_ids(grant)
    return user.roles == ["SAFETY_ENGINEER"] and (
        grant in user.permissions or user.staff_account_id in configured or user.subject in configured
    )


def visible_sop(row, user, today):
    if row.module != "sops" or user.roles == ["SAFETY_ENGINEER"]:
        return True
    return (row.status in ("Published", "Superseded", "Archived")
            and row.event_date <= today and row.data.get("access") != "Confidential")


def next_sop_status(row, user):
    if user.roles != ["SAFETY_ENGINEER"]:
        return None
    if row.status == "Draft":
        return "Under Review"
    if row.status == "Under Review" and hse_grant(user, SOP_REVIEW) and (
        row.data.get("_submitted_by", row.created_by) != user.username
    ):
        return "Approved"
    if hse_grant(user, SOP_PUBLICATION):
        return {"Approved": "Published", "Published": "Archived"}.get(row.status)
    return None
