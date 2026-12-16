"""HSE register definitions used by both validation and the workspace forms."""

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
PEOPLE = F("participants", "Attendance (one name per line)", "people")
WORKFLOW = ("Reported", "Investigating", "Corrective Action", "Closed")
REGISTERS = {
    "observations": register("Plant Observations", "OBS", "Observation title", "Observation date",
        ("Open", "Assigned", "In Progress", "Verification", "Closed"),
        [F("type", "Observation type", "select", required=True, options=("Unsafe Act", "Unsafe Condition")),
         TIME, DESCRIPTION, SEVERITY, F("reported_by", "Reported by", required=True), RESPONSIBLE, ACTION,
         F("target_date", "Target closure date", "date"), CLOSURE], files=("photos", "closure")),
    "equipment": register("Equipment Master", "EQ", "Equipment name", "Commissioning date",
        ("Active", "Inactive", "Out of Service", "Retired"),
        [F("category", "Equipment category", required=True), F("manufacturer", "Manufacturer"), F("model", "Model"),
         F("serial_number", "Serial number"), F("responsible", "Responsible person", required=True)]),
    "inspections": register("Third-Party Inspections", "INSP", "Inspection type", "Inspection date",
        ("Pending Inspection", "Valid", "Expiring Soon", "Expired", "Failed"),
        [F("agency", "Inspection agency"), F("inspector", "Inspector name"), F("certificate_number", "Certificate number"),
         F("expiry_date", "Validity expiry date", "date"),
         F("result", "Inspection result", "select", required=True, options=("Pending", "Passed", "Failed")),
         F("recommendations", "Recommendations", "textarea"), REMARKS], location="", files=("certificate",)),
    "incidents": register("Incidents & Accidents", "INC", "Incident title", "Incident date", WORKFLOW,
        [F("classification", "Classification", "select", required=True, options=("Incident", "Accident")),
         TIME, DESCRIPTION, SEVERITY, F("persons", "Persons involved", "textarea", sensitive=True),
         F("injury", "Injury or property damage", "textarea", sensitive=True),
         F("immediate_action", "Immediate action", "textarea"), F("root_cause", "Root cause", "textarea"),
         ACTION, F("preventive_action", "Preventive action", "textarea"), RESPONSIBLE, CLOSURE]),
    "near-misses": register("Near Miss Reporting", "NM", "Near miss title", "Near miss date", WORKFLOW,
        [TIME, DESCRIPTION, F("consequences", "Potential consequences", "textarea", required=True), SEVERITY,
         F("immediate_action", "Immediate action", "textarea"), ACTION, RESPONSIBLE, CLOSURE], files=("photos",)),
    "training": register("HSE Training", "TRN", "Training topic", "Training date", ("Scheduled", "Completed", "Cancelled"),
        [F("category", "Training category", required=True), F("trainer", "Trainer", required=True),
         F("duration", "Duration (minutes)", "positive", required=True), PEOPLE,
         F("employees", "Employee participants", "count", required=True), F("contractors", "Contractor participants", "count", required=True),
         F("assessment", "Assessment result"), REMARKS], files=("attendance", "certificate")),
    "toolbox": register("Toolbox Talks", "TBT", "Topic", "Talk date", ("Recorded",),
        [TIME, F("trainer", "Conducted by", required=True), F("department", "Department", required=True),
         F("attendees", "Number of attendees", "count", required=True), PEOPLE,
         F("duration", "Duration (minutes)", "positive", required=True),
         F("points", "Safety points discussed", "textarea", required=True), REMARKS], files=("attendance", "photos")),
    "hours": register("Safe Working Man-hours", "HRS", "", "Work date", ("Recorded",),
        [F("employees", "Employee count", "count", required=True), F("contractors", "Contractor count", "count", required=True),
         F("regular_hours", "Regular person-hours", "hours", required=True),
         F("overtime_hours", "Overtime person-hours", "hours", required=True), REMARKS], location="Department or plant area", files=()),
    "sops": register("SOP Management", "SOP", "SOP title", "Effective date", ("Draft", "Published", "Superseded"),
        [F("category", "Category", required=True), DESCRIPTION, F("version", "Version", required=True),
         F("review_date", "Review date", "date", required=True), F("owner", "Document owner", required=True)],
        location="Department", files=("sop",)),
}


def validate_data(module, data):
    if not isinstance(data, dict):
        raise HTTPException(422, "Invalid record fields")
    schema = REGISTERS[module]["fields"]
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
        count = validated["employees"] + validated["contractors"] if module == "training" else validated["attendees"]
        if len(attendance) > count:
            raise HTTPException(422, "Attendance names exceed the recorded participant count")
    return validated
