"""Exact registered material identities for authorized operational callers."""
from hashlib import sha256
import re

from sqlalchemy import func, select

from app.common.persistence.material_packages import identities, packages
from app.common.persistence.models import MaterialModel


_MAIN_MATERIAL_CODE = re.compile(r"(?<![\w-])(DG|AE)-(\d+)(?![\w-])", re.IGNORECASE | re.ASCII)


def display_material_code(value: str) -> str:
    return _MAIN_MATERIAL_CODE.sub(lambda code: f"{code[1].upper()}-{(code[2].lstrip('0') or '0').zfill(2)}", value)


def canonical_material_code_search(value: str) -> str:
    code = _MAIN_MATERIAL_CODE.fullmatch(value.strip())
    return f"{code[1].upper()}-{(code[2].lstrip('0') or '0').zfill(3)}" if code else value


def qr_fingerprint(payload: str) -> str:
    return sha256(payload.encode("utf-8")).hexdigest()


async def find_registered_material_qr(db, payload: str, supplier_id=None):
    if not payload or len(payload) > 8192 or "\x00" in payload:
        return None
    query = select(
        identities.c.id, identities.c.material_id, identities.c.payload, identities.c.kind, identities.c.name,
        identities.c.quantity, identities.c.uom, identities.c.tracking, MaterialModel.material_code.label("master_code"),
        MaterialModel.material_name.label("master_name"),
    ).select_from(identities.join(packages).join(MaterialModel, MaterialModel.id == packages.c.material_id)).where(
        identities.c.payload_hash == qr_fingerprint(payload), identities.c.payload == payload,
    )
    if supplier_id is not None:
        query = query.where(packages.c.supplier_id == supplier_id)
    return (await db.execute(query)).one_or_none()


async def registered_package_for_code(db, code: str):
    return await db.scalar(select(packages.c.material_id).join(
        MaterialModel, MaterialModel.id == packages.c.material_id,
    ).where(func.upper(MaterialModel.material_code) == code.strip().upper()))


async def registered_receipt_batches(db, material_id):
    from app.modules.receiving.infrastructure.persistence.models import GrnBatchModel, GrnLineModel, GrnModel

    return (await db.execute(select(GrnBatchModel.batch_number, GrnModel.grn_number)
        .join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
        .join(GrnModel, GrnModel.id == GrnLineModel.grn_id)
        .where(GrnLineModel.material_package_id == material_id, GrnBatchModel.superseded.is_(False))
        .limit(2))).all()
