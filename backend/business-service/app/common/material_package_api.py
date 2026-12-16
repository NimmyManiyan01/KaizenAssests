"""Authorized registration and lookup for physical material packages."""
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

import cv2
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.common.persistence.material_packages import bom, catalogue, identities, packages, templates
from app.common.material_identity import canonical_material_code_search, find_registered_material_qr, qr_fingerprint as fingerprint
from app.common.material_package_tracking import package_tracking
from app.common.persistence.models import MaterialModel, supplier_material_link
from app.database.session import UnitOfWork, get_uow
from app.security.dependencies import CurrentUser, get_current_user
from app.security.supplier_scope import MATERIAL_PACKAGE_API

router = APIRouter(prefix=MATERIAL_PACKAGE_API, tags=["material-packages"])
MAX_UPLOAD = 5 * 1024 * 1024
MAX_LABELS = 1000
MEDIA_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg"}
MediaFile = Annotated[UploadFile, File()]
MaterialType = Literal["DG", "AE"]
Uom = Literal["PCS", "SET", "BUNDLE", "KG", "LITER", "METER", "BOX"]


class ComponentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    component_id: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=256)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=4)
    uom: Uom
    tracking: Literal["INDIVIDUAL", "BATCH"]

    @model_validator(mode="after")
    def validate_component(self):
        if (self.component_id is None) == (self.name is None):
            raise ValueError("Choose a catalogue component or supply an additional component name")
        if self.tracking == "INDIVIDUAL" and (
            self.quantity != self.quantity.to_integral_value() or self.uom not in {"PCS", "SET", "BUNDLE", "BOX"}
        ):
            raise ValueError("Individual tracking requires a whole count in PCS, SET, BUNDLE or BOX")
        return self

    @property
    def label_count(self):
        return int(self.quantity) if self.tracking == "INDIVIDUAL" else 1


class AdditionalComponentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=256)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=4)
    uom: Uom
    tracking: Literal["INDIVIDUAL", "BATCH"]

    @model_validator(mode="after")
    def validate_component(self):
        if self.tracking == "INDIVIDUAL" and (
            self.quantity != self.quantity.to_integral_value() or self.uom not in {"PCS", "SET", "BUNDLE", "BOX"}
        ):
            raise ValueError("Individual tracking requires a whole count in PCS, SET, BUNDLE or BOX")
        return self

    @property
    def label_count(self):
        return int(self.quantity) if self.tracking == "INDIVIDUAL" else 1


class MaterialNotes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(default="", max_length=2000)


class MaterialPackageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    material_code: str | None = Field(default=None, min_length=6, max_length=32, pattern=r"^(DG|AE)-\d{3,}$")
    type: MaterialType | None = None
    status: Literal["Active", "Inactive"] | None = None
    material_name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_update(self):
        if all(value is None for value in (self.material_code, self.type, self.status, self.material_name, self.description)):
            raise ValueError("Provide at least one material detail to update")
        if self.material_name is not None and not self.material_name.strip():
            raise ValueError("Material name cannot be empty")
        return self


class Registration(MaterialNotes):
    type: MaterialType
    additional_components: list[AdditionalComponentInput] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_registration(self):
        if sum(component.label_count for component in self.additional_components) > MAX_LABELS:
            raise ValueError(f"Register up to {MAX_LABELS} child labels in one package")
        return self


class QrLookup(BaseModel):
    payload: str = Field(min_length=1, max_length=8192, pattern=r"^[^\x00]+$")


def supplier_scope(user: CurrentUser, *, write: bool = False) -> UUID | None:
    if user.roles == ["HEAD_ADMIN"] and user.staff_account_id and user.session_id and not write:
        return None
    required = "material:write" if write else "material:read"
    if user.roles == ["SUPPLIER"] and required in user.permissions:
        try:
            return UUID(str(user.raw_claims.get("supplier_id")))
        except ValueError:
            pass
    raise HTTPException(403, "Material Master access is restricted")


def decode_parent(data: bytes, filename: str, content_type: str):
    suffix = Path(filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg"}:
        raise HTTPException(422, "Upload a PNG, JPG or JPEG image")
    try:
        with Image.open(BytesIO(data)) as image:
            mime = MEDIA_TYPES.get(image.format)
            if (mime is None or mime != content_type or (suffix == ".png") != (mime == "image/png")
                or image.width * image.height > 16_000_000 or getattr(image, "n_frames", 1) != 1):
                raise ValueError
            image.verify()
        with Image.open(BytesIO(data)) as image:
            pixels = np.asarray(image.convert("L"))
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Upload a valid PNG or JPEG image up to 16 megapixels") from exc

    detector = cv2.QRCodeDetector()
    try:
        found, corners = detector.detectMulti(pixels)
        if found and len(corners) > 1:
            raise HTTPException(422, "The image contains multiple QR codes. Upload only the original Parent QR")
        values, points = cv2.wechat_qrcode_WeChatQRCode().detectAndDecode(pixels)
        if len(values) > 1 or len(points) > 1:
            raise HTTPException(422, "The image contains multiple QR codes. Upload only the original Parent QR")
        payload = values[0] if values else detector.detectAndDecode(pixels)[0]
    except (cv2.error, UnicodeError) as exc:
        raise HTTPException(422, "The image does not contain a readable text QR") from exc
    if not payload or "\x00" in payload or len(payload) > 8192:
        raise HTTPException(422, "The image does not contain a readable text QR")
    return payload, mime


async def read_parent(file: UploadFile):
    try:
        data = await file.read(MAX_UPLOAD + 1)
    finally:
        await file.close()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(422, "Upload a QR image no larger than 5 MB")
    payload, mime = await run_in_threadpool(decode_parent, data, file.filename or "", file.content_type or "")
    return data, payload, mime


async def reject_existing_qr(db, payload: str):
    if await db.scalar(select(identities.c.id).where(identities.c.payload_hash == fingerprint(payload))):
        raise HTTPException(409, "This Parent QR is already registered or matches an existing Child QR")


def scoped(statement, supplier_id):
    return statement.where(packages.c.supplier_id == supplier_id) if supplier_id is not None else statement


def package_query():
    return select(MaterialModel, packages.c.template_code).join(packages, packages.c.material_id == MaterialModel.id)


async def package_detail(db, material_id: UUID, supplier_id):
    row = (await db.execute(scoped(package_query().where(packages.c.material_id == material_id), supplier_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Material package not found")
    material, code = row
    records = (await db.execute(select(
        identities.c.payload, identities.c.kind, identities.c.name,
        identities.c.quantity, identities.c.uom, identities.c.tracking,
    ).where(identities.c.material_id == material_id).order_by(identities.c.position))).mappings().all()
    parent, *children = records
    detail = {
        **summary(material, code), "parent_qr": parent["payload"], "children": [dict(child) for child in children],
    }
    position, components = (await package_tracking(db, [material]))[material_id]
    detail["position"] = position
    for child in detail["children"]:
        child["position"] = components[child["payload"]]
    return detail


def summary(material, code):
    return {
        "id": material.id, "code": material.material_code, "name": material.material_name, "type": code,
        "status": material.status, "description": material.description, "registered_at": material.created_at,
    }


async def resolve_material_qr(db, payload: str, supplier_id: UUID | None):
    """Resolve an exact registered identity inside the caller's verified supplier scope."""
    match = await find_registered_material_qr(db, payload, supplier_id)
    if match is None:
        raise HTTPException(404, "QR was not found in your material records")
    detail = await package_detail(db, match.material_id, supplier_id)
    return {
        "package": detail,
        "matched_child": next((child for child in detail["children"] if child["payload"] == payload), None)
        if match.kind == "CHILD" else None,
    }


@router.get("/templates")
async def get_templates(user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    supplier_scope(user)
    db = uow.session
    types = (await db.execute(select(templates).order_by(templates.c.code.desc()))).mappings().all()
    records = (await db.execute(select(bom, catalogue.c.name).join(catalogue).order_by(catalogue.c.id))).mappings().all()
    result = []
    for row in types:
        next_number = 1
        while await db.scalar(select(MaterialModel.id).where(
            func.upper(MaterialModel.material_code) == f"{row['code']}-{next_number:03}",
        )):
            next_number += 1
        result.append({
            "code": row["code"], "name": row["name"], "provisional": row["provisional"],
            "next_code": f"{row['code']}-{next_number:03}",
            "components": [dict(component) for component in records if component["template_code"] == row["code"]],
        })
    return result


@router.get("")
async def list_packages(
    search: str = Query(default="", max_length=8192),
    type: MaterialType | None = None,
    status: Literal["Active", "Inactive"] | None = None,
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
):
    owner = supplier_scope(user)
    db = uow.session
    query = scoped(package_query(), owner)
    if type:
        query = query.where(packages.c.template_code == type)
    if status:
        query = query.where(MaterialModel.status == status)
    if search:
        if "\x00" in search:
            raise HTTPException(422, "Search cannot contain a null character")
        qr_match = exists(select(1).where(
            identities.c.material_id == packages.c.material_id,
            or_(identities.c.payload_hash == fingerprint(search), identities.c.name.icontains(search, autoescape=True)),
        ))
        code_clauses = [MaterialModel.material_code.icontains(search, autoescape=True)]
        canonical_code = canonical_material_code_search(search)
        if canonical_code != search:
            code_clauses.append(func.upper(MaterialModel.material_code) == canonical_code)
        query = query.where(or_(*code_clauses, MaterialModel.material_name.icontains(search, autoescape=True), qr_match))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await db.execute(query.order_by(MaterialModel.created_at.desc(), MaterialModel.id).offset(offset).limit(15))).all()
    counts = dict((await db.execute(scoped(select(
        packages.c.template_code, func.count(),
    ).group_by(packages.c.template_code), owner))).all())
    targets = dict((await db.execute(select(templates.c.code, templates.c.planned))).all())
    children = await db.scalar(scoped(select(func.count()).select_from(identities.join(
        packages, packages.c.material_id == identities.c.material_id,
    )).where(identities.c.kind == "CHILD"), owner))
    positions = await package_tracking(db, [material for material, _ in rows], search)
    return {
        "total": total, "items": [
            {**summary(material, code), "position": positions[material.id][0]} for material, code in rows
        ],
        "targets": targets, "registered": counts, "child_count": children, "can_write": owner is not None and "material:write" in user.permissions,
    }


@router.post("/validate")
async def validate_upload(
    image: MediaFile, user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow),
):
    supplier_scope(user, write=True)
    _, payload, _ = await read_parent(image)
    await reject_existing_qr(uow.session, payload)
    return {"payload": payload}


@router.post("", status_code=201)
async def register_package(
    image: MediaFile, registration: Annotated[str, Form(max_length=50_000)],
    user: CurrentUser = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
):
    owner = supplier_scope(user, write=True)
    try:
        payload = Registration.model_validate_json(registration)
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_context=False)[0]
        raise HTTPException(422, issue["msg"]) from exc
    data, parent, mime = await read_parent(image)
    db = uow.session
    # Serialize allocations for this material type. The QR registry separately enforces global uniqueness.
    template = (await db.execute(select(templates).where(
        templates.c.code == payload.type,
    ).with_for_update())).mappings().one_or_none()
    if template is None:
        raise HTTPException(409, "This material template is unavailable")
    await reject_existing_qr(db, parent)

    template_components = (await db.execute(
        select(
            bom.c.component_id, catalogue.c.name, bom.c.quantity, bom.c.uom, bom.c.tracking,
        ).join(catalogue, catalogue.c.id == bom.c.component_id).where(bom.c.template_code == payload.type)
        .order_by(bom.c.component_id),
    )).mappings().all()
    if not template_components:
        raise HTTPException(409, "This material template has no configured standard sub-materials")
    if any(component["quantity"] is None or component["uom"] is None or component["tracking"] is None
           for component in template_components):
        raise HTTPException(409, "The standard sub-material template configuration is incomplete")
    try:
        standard_components = [ComponentInput(
            component_id=component["component_id"], quantity=component["quantity"],
            uom=component["uom"], tracking=component["tracking"],
        ) for component in template_components]
    except ValueError as exc:
        raise HTTPException(409, "The standard sub-material template configuration is invalid") from exc
    components = [*standard_components, *(
        ComponentInput(name=component.name, quantity=component.quantity, uom=component.uom, tracking=component.tracking)
        for component in payload.additional_components
    )]
    if sum(component.label_count for component in components) > MAX_LABELS:
        raise HTTPException(422, f"Register up to {MAX_LABELS} child labels in one package")
    component_names = {component["component_id"]: component["name"] for component in template_components}
    # Prefer the first free code in each independent DG/AE sequence. The
    # template counter is only a hint and may be ahead after test cleanup.
    number = 1
    while True:
        code = f"{payload.type}-{number:03}"
        if not await db.scalar(select(MaterialModel.id).where(func.upper(MaterialModel.material_code) == code)):
            break
        number += 1

    material_id = uuid4()
    child_rows = []
    sub_materials = []
    preferred_ids = [f"{code}-SM-{position:03}" for position in range(
        1, sum(component.label_count for component in components) + 1,
    )]
    occupied = set(await db.scalars(select(identities.c.payload_hash).where(
        identities.c.payload_hash.in_([fingerprint(item) for item in preferred_ids]),
    )))
    for component_no, component in enumerate(components, 1):
        name = component_names.get(component.component_id) if component.component_id is not None else component.name
        if not name:
            raise HTTPException(422, "A selected component is not in this material template")
        # The existing catalogue exposes composition to ASN callers. Only the protected
        # package API exposes the actual QR identities.
        sub_materials.append(dict(
            code=f"{code}-COMP-{component_no:03}", name=name, quantity=float(component.quantity), uom=component.uom,
        ))
        for _ in range(component.label_count):
            position = len(child_rows) + 1
            identifier = preferred_ids[position - 1]
            # A supplier may have used this text already. Retain the existing identity and choose a distinct one.
            if identifier == parent or fingerprint(identifier) in occupied:
                identifier = f"{identifier}-{uuid4().hex[:12]}"
            quantity = Decimal(1) if component.tracking == "INDIVIDUAL" else component.quantity
            child_rows.append(dict(
                id=uuid4(), material_id=material_id, payload=identifier, payload_hash=fingerprint(identifier),
                kind="CHILD", position=position, component_id=component.component_id,
                name=name, quantity=quantity, uom=component.uom, tracking=component.tracking,
            ))

    try:
        db.add(MaterialModel(id=material_id, material_code=code, material_name=template["name"],
                             category=payload.type, base_uom="SET", status="Active", sub_materials=sub_materials,
                             description=payload.description.strip() or None, created_by=user.username))
        await db.flush()
        await db.execute(supplier_material_link.insert().values(supplier_id=owner, material_id=material_id))
        await db.execute(packages.insert().values(
            material_id=material_id, supplier_id=owner, template_code=payload.type, original_image=data, image_type=mime,
        ))
        await db.execute(identities.insert().values(
            id=uuid4(), material_id=material_id, payload=parent, payload_hash=fingerprint(parent), kind="PARENT", position=0,
        ))
        await db.execute(identities.insert(), child_rows)
        await db.execute(templates.update().where(templates.c.code == payload.type).values(next_number=number + 1))
        await uow.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "This material code or QR was registered concurrently. Review existing materials and retry.") from exc
    return await package_detail(db, material_id, owner)


@router.post("/lookup")
async def lookup(payload: QrLookup, user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    return await resolve_material_qr(uow.session, payload.payload, supplier_scope(user))


@router.get("/{material_id}")
async def get_package(material_id: UUID, user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    return await package_detail(uow.session, material_id, supplier_scope(user))


@router.get("/{material_id}/image")
async def get_original_image(material_id: UUID, user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    row = (await uow.session.execute(scoped(select(packages.c.original_image, packages.c.image_type).where(
        packages.c.material_id == material_id,
    ), supplier_scope(user)))).one_or_none()
    if row is None:
        raise HTTPException(404, "Material package not found")
    return Response(row.original_image, media_type=row.image_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.patch("/{material_id}")
async def edit_package(
    material_id: UUID, payload: MaterialPackageUpdate, user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow),
):
    owner = supplier_scope(user, write=True)
    material = await uow.session.scalar(scoped(package_query().where(packages.c.material_id == material_id), owner))
    if material is None:
        raise HTTPException(404, "Material package not found")
    current_type = await uow.session.scalar(select(packages.c.template_code).where(packages.c.material_id == material_id))
    next_type = payload.type or current_type
    next_code = payload.material_code or material.material_code
    if not next_code.startswith(f"{next_type}-"):
        raise HTTPException(422, "The master code prefix must match the selected material type")
    duplicate_code = await uow.session.scalar(select(MaterialModel.id).where(
        func.upper(MaterialModel.material_code) == next_code.upper(), MaterialModel.id != material_id,
    ).limit(1))
    if duplicate_code:
        raise HTTPException(409, "That master material code is already in use")
    if next_type != current_type:
        target_components = set(await uow.session.scalars(select(bom.c.component_id).where(bom.c.template_code == next_type)))
        package_components = set(await uow.session.scalars(select(identities.c.component_id).where(
            identities.c.material_id == material_id, identities.c.kind == "CHILD", identities.c.component_id.is_not(None),
        )))
        if not target_components or not package_components.issubset(target_components):
            raise HTTPException(409, "The package components are not compatible with the selected material type")
        await uow.session.execute(packages.update().where(packages.c.material_id == material_id).values(template_code=next_type))
        material.category = next_type
    material.material_code = next_code
    if payload.status is not None:
        material.status = payload.status
    if payload.material_name is not None:
        material.material_name = payload.material_name.strip()
    if payload.description is not None:
        material.description = payload.description.strip() or None
    material.updated_by = user.username
    await uow.commit()
    return await package_detail(uow.session, material_id, owner)
