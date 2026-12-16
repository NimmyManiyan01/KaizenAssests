"""Validation and persistence for inspection of physically issued materials."""
import base64
import binascii
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO

from fastapi import HTTPException
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, ForeignKey, JSON, String, Table, select

from app.common.material_identity import find_registered_material_qr, registered_package_for_code
from app.common.persistence.material_packages import identities
from app.database.base import Base, GUID

inspections = Table(
    "assembly_receipt_inspection", Base.metadata,
    Column("id", GUID(), primary_key=True),
    Column("order_id", GUID(), ForeignKey("assembly_order.id", ondelete="RESTRICT"), nullable=False, index=True),
    Column("request_id", GUID(), ForeignKey("material_request.id", ondelete="RESTRICT"), nullable=False),
    Column("issue_id", GUID(), ForeignKey("material_issue.id", ondelete="RESTRICT"), nullable=False),
    Column("inspector_id", GUID(), ForeignKey("user_account.id", ondelete="RESTRICT"), nullable=False),
    Column("inspector", String(128), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("status", String(16), nullable=False),
    Column("project_unit", JSON(), nullable=False),
    Column("results", JSON(), nullable=False),
)


class ComponentResult(BaseModel, extra="forbid"):
    key: str = Field(max_length=100)
    scanned_qr: str = Field(default="", max_length=8192)
    accepted: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    damaged: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    rejected: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    missing: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    remarks: str = Field(default="", max_length=1000)
    photo: str | None = Field(default=None, max_length=700000)


class ReceiptInspection(BaseModel, extra="forbid"):
    submission_id: uuid.UUID
    exceptions: bool = False
    components: list[ComponentResult] = Field(min_length=1, max_length=200)


def check_photo(photo: str) -> None:
    header, _, data = photo.partition(",")
    formats = {"data:image/jpeg;base64": "JPEG", "data:image/png;base64": "PNG"}
    try:
        expected = formats.get(header)
        if expected:
            with Image.open(BytesIO(base64.b64decode(data, validate=True)), formats=[expected]) as image:
                if image.width * image.height <= 20_000_000:
                    image.verify()
                    return
    except (ValueError, OSError, SyntaxError, binascii.Error, Image.DecompressionBombError):
        pass
    raise HTTPException(422, "Inspection evidence must be a valid JPEG or PNG.")


async def issued_components(db, issue_items) -> list[dict]:
    components = []
    seen = set()
    for index, item in enumerate(issue_items or []):
        issued = Decimal(str(item.get("issued_quantity", item.get("picked_quantity", 0)) or 0))
        if issued <= 0:
            continue
        segments = item.get("qc_pick_scans") or [{"quantity": str(issued), "qr": item.get("material_scan")}]
        package_id = await registered_package_for_code(db, item["material_code"])
        if sum(Decimal(str(segment["quantity"])) for segment in segments) != issued:
            raise HTTPException(409, "Warehouse must reconcile the recorded pick quantities before inspection.")
        quantities_by_qr: dict[str, Decimal] = {}
        for segment in segments:
            qr = segment.get("qr") or ""
            quantities_by_qr[qr] = quantities_by_qr.get(qr, Decimal(0)) + Decimal(str(segment["quantity"]))
        for offset, (payload, quantity) in enumerate(quantities_by_qr.items()):
            registered = await find_registered_material_qr(db, payload)
            if package_id and (not registered or registered.kind != "PARENT" or registered.material_id != package_id):
                raise HTTPException(409, "Warehouse must reconcile the issued package with its original Parent QR.")
            if registered and registered.kind == "PARENT" and quantity != 1:
                raise HTTPException(409, "Each physical package must be issued with its own Parent QR.")
            if registered and registered.kind == "PARENT":
                rows = (await db.execute(select(identities).where(
                    identities.c.material_id == registered.material_id,
                    identities.c.kind == "CHILD",
                ).order_by(identities.c.position))).mappings().all()
                if not rows:
                    raise HTTPException(409, "The issued package has no registered Child QRs.")
            elif registered:
                rows = [{"id": registered.id, "payload": payload, "name": registered.name,
                         "quantity": registered.quantity, "uom": registered.uom, "tracking": registered.tracking}]
            else:
                rows = [None]
            parent = (await db.scalar(select(identities.c.payload).where(
                identities.c.material_id == registered.material_id, identities.c.kind == "PARENT"
            ))) if registered else None
            for row in rows:
                identity = str(row["id"]) if row else None
                if identity and identity in seen:
                    raise HTTPException(409, "A Child QR appears in multiple issued lines. Warehouse must reconcile the issue.")
                if identity:
                    seen.add(identity)
                amount = Decimal(str(row["quantity"])) if registered and registered.kind == "PARENT" else quantity
                if row and amount > Decimal(str(row["quantity"])):
                    raise HTTPException(409, "Issued quantity exceeds the registered Child QR quantity.")
                components.append({
                    "key": identity or f"issue-{index}-{offset}",
                    "material_code": item["material_code"],
                    "name": row["name"] if row else item.get("material_name") or item["material_code"],
                    "master_code": registered.master_code if registered else None,
                    "parent_qr": parent,
                    "child_qr": row["payload"] if row else None,
                    "issued_qr": row["payload"] if row else payload or None,
                    "expected": str(amount if row else item.get("requested_quantity") or issued),
                    "issued": str(amount),
                    "tracking": row["tracking"] if row else None,
                    "uom": row["uom"] if row else item.get("uom") or "PCS",
                })
    return components


def validate_results(expected: list[dict], submitted: ReceiptInspection) -> list[dict]:
    by_key = {item.key: item for item in submitted.components}
    if not expected or len(by_key) != len(submitted.components) or set(by_key) != {line["key"] for line in expected}:
        raise HTTPException(422, "Complete the inspection for each issued component exactly once.")
    results = []
    evidence_size = 0
    for line in expected:
        item = by_key[line["key"]]
        physical = item.accepted + item.damaged + item.rejected
        if physical + item.missing != Decimal(line["issued"]):
            raise HTTPException(422, f"Inspection quantities must add up to the issued quantity for {line['name']}.")
        if line["tracking"] == "INDIVIDUAL" and any(
            value not in (0, 1) for value in (item.accepted, item.damaged, item.rejected, item.missing)
        ):
            raise HTTPException(422, f"Select one result for the individually tracked {line['name']}.")
        if (item.scanned_qr or (physical > 0 and line["issued_qr"])) and item.scanned_qr != line["issued_qr"]:
            raise HTTPException(422, f"Scan the exact issued QR for {line['name']}.")
        failed = bool(item.damaged or item.rejected or item.missing)
        if failed and not item.remarks.strip():
            raise HTTPException(422, f"Add a remark for {line['name']}.")
        if (item.damaged or item.rejected) and not item.photo:
            raise HTTPException(422, f"Attach a photo for {line['name']}.")
        if item.photo:
            check_photo(item.photo)
            evidence_size += len(item.photo)
        if evidence_size > 8_000_000:
            raise HTTPException(422, "The inspection photos exceed the combined upload limit.")
        results.append({**line, **item.model_dump(mode="json"), "received": str(physical), "failed": failed})
    if submitted.exceptions != any(line["failed"] for line in results):
        raise HTTPException(422, "Use Submit Inspection Exceptions for damaged, rejected or missing quantities.")
    return results


async def latest_status(db, order_id):
    return await db.scalar(select(inspections.c.status).where(inspections.c.order_id == order_id)
                           .order_by(inspections.c.created_at.desc(), inspections.c.id.desc()).limit(1))


def inspection_values(payload, order, request, issue, user, project_unit, results):
    return dict(
        id=payload.submission_id, order_id=order.id, request_id=request.id, issue_id=issue.id,
        inspector_id=uuid.UUID(user.staff_account_id), inspector=user.username,
        created_at=datetime.now(timezone.utc), status="EXCEPTIONS" if payload.exceptions else "PASSED",
        project_unit=project_unit, results=results,
    )
