"""HSE register definitions used by both validation and the workspace forms."""

import os
from datetime import date, time
from decimal import Decimal

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError


def field(key, label, kind="text", *, required=False, options=(), sensitive=False):
    return dict(key=key, label=label, kind=kind, required=required, options=options, sensitive=sensitive)


def register(label, prefix, title, date_label, statuses, fields, *, location="Plant location", files=("photos", "documents")):
    return dict(label=label, prefix=prefix, title_label=title, date_label=date_label, location_label=location,
                statuses=statuses, fields=fields, files=files)


F = field
SEVERITY = F("severity", "Severity", "select", required=True, options=("Low", "Medium", "High", "Critical"))
DESCRIPTION = F("description", "Description", "textarea", required=True)
TIME = F("time", "Time (IST)", "time", required=True)
RESPONSIBLE = F("responsible", "Responsible person or department")
ACTION = F("corrective_action", "Corrective action", "textarea")
CLOSURE = F("closure_remarks", "Closure remarks", "textarea")
REMARKS = F("remarks", "Remarks", "textarea")
INVESTIGATION = ("Reported", "Under Investigation", "Corrective Action", "Pending Verification", "Closed")
CORRECTION = ("Assigned", "In Progress", "Pending Verification", "Closed")
SITE = [F("plant", "Plant"), F("area", "Area")]
TARGET = F("target_date", "Target completion date", "date")
ASSIGNEE = F("assignee_username", "Assigned staff username")
INSTRUCTIONS = F("assignee_instructions", "Corrective action instructions for assignee (no personal information)", "textarea")
INCIDENT_CLASSES = tuple(dict.fromkeys(
    label.strip() for label in os.getenv("HSE_INCIDENT_CLASSIFICATIONS", "Incident,Accident").split(",")
    if label.strip() and len(label.strip()) <= 180
)) or ("Incident", "Accident")
REGISTERS = {
    "observations": register("Plant Observations", "OBS", "Observation title", "Observation date",
        ("Open", *CORRECTION),
        [F("type", "Observation type", "select", required=True, options=("Unsafe Act", "Unsafe Condition")),
         TIME, DESCRIPTION, SEVERITY, F("reported_by", "Reported by", required=True), RESPONSIBLE, ACTION,
         *SITE, F("category", "Category"), ASSIGNEE, INSTRUCTIONS, TARGET, CLOSURE], files=("photos", "documents", "closure")),
    "equipment": register("Equipment Master", "EQ", "Equipment name", "Registration date",
        ("Active", "Inactive", "Out of Service", "Retired"),
        [F("category", "Equipment category", required=True), F("manufacturer", "Manufacturer"), F("model", "Model"),
         F("serial_number", "Serial number"), F("responsible", "Responsible person", required=True), *SITE]),
    "inspections": register("Third-Party Inspections", "INSP", "Inspection type", "Inspection date",
        ("Inspection Pending", "Valid", "Expiring Soon", "Expired", "Failed"),
        [F("agency", "Inspection agency"), F("inspector", "Inspector name"), F("certificate_number", "Certificate number"),
         F("valid_from", "Certificate validity start", "date"), F("expiry_date", "Validity expiry date", "date"),
         F("result", "Inspection result", "select", required=True, options=("Pending", "Passed", "Failed")),
         F("recommendations", "Recommendations", "textarea"), REMARKS], location="", files=("certificate", "documents")),
    "incidents": register("Incidents & Accidents", "INC", "Incident title (no personal information)", "Incident date", INVESTIGATION,
        [F("classification", "Classification", "select", required=True, options=INCIDENT_CLASSES),
         TIME, DESCRIPTION, SEVERITY, F("persons", "Persons involved", "textarea", sensitive=True),
         F("injury", "Injury or property damage", "textarea", sensitive=True),
         F("immediate_action", "Immediate action", "textarea"), F("root_cause", "Root cause", "textarea"),
         F("findings", "Investigation findings", "textarea", sensitive=True),
         ACTION, F("preventive_action", "Preventive action", "textarea"), RESPONSIBLE, CLOSURE,
         *SITE, F("reported_by", "Reporter", sensitive=True), ASSIGNEE, INSTRUCTIONS, TARGET], files=("photos", "documents", "closure")),
    "near-misses": register("Near Miss Reporting", "NM", "Near miss title", "Near miss date", ("Reported", *CORRECTION),
        [TIME, DESCRIPTION, F("consequences", "Potential consequences", "textarea", required=True), SEVERITY,
         F("immediate_action", "Immediate action", "textarea"), ACTION, RESPONSIBLE, CLOSURE,
         *SITE, F("reported_by", "Reporter"), ASSIGNEE, INSTRUCTIONS, TARGET], files=("photos", "documents", "closure")),
    "training": register("HSE Training", "TRN", "Training topic", "Training date", ("Planned", "Completed", "Cancelled"),
        [F("category", "Training category", required=True), F("trainer", "Trainer", required=True),
         F("description", "Description", "textarea"), F("objectives", "Objectives", "textarea"), *SITE,
         F("delivery", "Training type", "select", options=("Internal", "External")),
         F("start_time", "Start time (IST)", "time"), F("end_time", "End time (IST)", "time"),
         F("duration", "Duration (minutes)", "positive"),
         F("assessment", "Assessment summary"), REMARKS], files=("attendance", "certificate", "photos", "documents")),
    "toolbox": register("Toolbox Talks", "TBT", "Topic", "Talk date", ("Completed",),
        [TIME, F("trainer", "Conducted by", required=True), F("department", "Department", required=True),
         F("description", "Description", "textarea"), *SITE,
         F("duration", "Duration (minutes)", "positive", required=True),
         F("points", "Safety points discussed", "textarea", required=True), REMARKS], files=("attendance", "photos", "documents")),
    "hours": register("Safe Working Man-hours", "HRS", "", "Work date", ("Recorded",),
        [*SITE, F("company", "Contractor / company"), F("responsible", "Responsible person"),
         F("employees", "Employee count", "count", required=True), F("contractors", "Contractor count", "count", required=True),
         F("entry_mode", "Entry mode", "select", options=("Actual totals", "Equal hours")),
         F("regular_hours", "Actual regular person-hours", "hours"),
         F("overtime_hours", "Actual overtime person-hours", "hours"),
         F("regular_per_worker", "Regular hours per worker", "hours"), F("overtime_workers", "Overtime worker count", "count"),
         F("overtime_per_worker", "Overtime hours per overtime worker", "hours"), REMARKS],
        location="Department or plant area", files=("documents",)),
    "sops": register("SOP Management", "SOP", "SOP title", "Effective date", ("Draft", "Under Review", "Approved", "Published", "Superseded", "Archived"),
        [F("category", "Category", required=True), DESCRIPTION, F("version", "Version", required=True),
         F("review_date", "Review date", "date", required=True), F("owner", "Document owner", required=True),
         F("access", "Document access", "select", options=("HSE monitoring", "Confidential")), REMARKS],
        location="Department", files=("sop",)),
}


def validate_data(module, data):
    if not isinstance(data, dict):
        raise HTTPException(422, "Invalid record fields")
    schema = REGISTERS[module]["fields"]
    # Legacy integrations can still submit aggregate counts or names.
    if module in ("training", "toolbox"):
        keys = ("employees", "contractors") if module == "training" else ("attendees",)
        schema = [*schema, F("participants", "Legacy participant names", "people"), *(F(key, key, "count") for key in keys)]
    if data.keys() - {entry["key"] for entry in schema}:
        raise HTTPException(422, "Unsupported record fields")
    validated = {}
    for entry in schema:
        key, label, kind = entry["key"], entry["label"], entry["kind"]
        value = data.get(key)
        if isinstance(value, str):
            value = value.strip()
        if value is None or value == "":
            if entry["required"]:
                raise HTTPException(422, f"{label} is required")
            continue
        try:
            if kind in ("count", "positive", "hours"):
                if isinstance(value, bool):
                    raise ValueError()
                amount = Decimal(str(value))
                if not amount.is_finite() or amount < int(kind == "positive") or amount > 1_000_000:
                    raise ValueError()
                if kind != "hours" and amount != amount.to_integral_value():
                    raise ValueError()
                if kind == "hours" and amount != amount.quantize(Decimal("0.01")):
                    raise ValueError()
                value = str(amount) if kind == "hours" else int(amount)
            elif kind in ("date", "time"):
                parsed = TypeAdapter(date if kind == "date" else time).validate_python(value)
                if isinstance(parsed, time) and parsed.tzinfo is not None:
                    raise ValueError()
                value = parsed.isoformat()
            elif not isinstance(value, str) or len(value) > (4000 if kind in ("textarea", "people") else 180):
                raise ValueError()
            elif kind == "select" and value not in entry["options"]:
                raise ValueError()
        except (ValidationError, ArithmeticError, ValueError) as exc:
            raise HTTPException(422, f"Enter a valid value for {label}") from exc
        validated[key] = value
    if module in ("training", "toolbox"):
        attendance = [line.strip() for line in validated.get("participants", "").splitlines() if line.strip()]
        count = validated.get("employees", 0) + validated.get("contractors", 0) if module == "training" else validated.get("attendees", 0)
        if len(attendance) > count:
            raise HTTPException(422, "Attendance names exceed the recorded participant count")
        if len({name.casefold() for name in attendance}) != len(attendance):
            raise HTTPException(422, "Duplicate attendance name")
    if module == "training":
        start, end = validated.get("start_time"), validated.get("end_time")
        if start or end:
            if not start or not end or end <= start:
                raise HTTPException(422, "Enter start and end times on the training date in order")
            minutes = lambda value: int(value[:2]) * 60 + int(value[3:5])
            validated["duration"] = minutes(end) - minutes(start)
        if not validated.get("duration") or validated["duration"] > 1440:
            raise HTTPException(422, "Enter a positive training duration of up to 24 hours")
    if module == "hours":
        workers = validated["employees"] + validated["contractors"]
        if workers < 1:
            raise HTTPException(422, "Enter at least one worker")
        if validated.get("entry_mode") == "Equal hours":
            regular = Decimal(validated.get("regular_per_worker", "0"))
            overtime = Decimal(validated.get("overtime_per_worker", "0"))
            overtime_workers = validated.get("overtime_workers", 0)
            if overtime_workers > workers or regular + overtime > 24 or (overtime > 0) != (overtime_workers > 0):
                raise HTTPException(422, "Check overtime worker counts and hours per worker")
            regular, overtime = regular * workers, overtime * overtime_workers
        else:
            if "regular_hours" not in validated or "overtime_hours" not in validated:
                raise HTTPException(422, "Enter both actual person-hour totals")
            regular, overtime = Decimal(validated["regular_hours"]), Decimal(validated["overtime_hours"])
        if regular + overtime > workers * 24:
            raise HTTPException(422, "Total person-hours exceed 24 hours per worker")
        validated.update(regular_hours=str(regular), overtime_hours=str(overtime), total_hours=str(regular + overtime))
    return validated
