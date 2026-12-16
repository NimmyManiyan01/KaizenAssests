"""Shipment allocation for individually registered DG and AE packages."""

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from app.common.persistence.material_packages import packages
from app.common.persistence.models import AsnLineModel, AsnModel, MaterialModel
from app.modules.gate.infrastructure.persistence.models import GateEntryModel


def package_asns(material_id, supplier_id, material_code):
    return (
        select(AsnModel)
        .join(AsnLineModel, AsnLineModel.asn_id == AsnModel.id)
        .where(
            AsnModel.supplier_id == supplier_id,
            or_(
                AsnLineModel.material_id == material_id,
                and_(
                    AsnLineModel.material_id.is_(None),
                    func.upper(func.trim(AsnLineModel.item_code)) == func.upper(material_code),
                ),
            ),
        )
    )


def claimed_package_asns(material_id, supplier_id, material_code):
    return package_asns(material_id, supplier_id, material_code).where(
        or_(
            and_(
                AsnModel.superseded_at.is_(None),
                func.upper(AsnModel.status).not_in(("CANCELLED", "SUPERSEDED")),
            ),
            AsnModel.dispatched_at.is_not(None),
            select(GateEntryModel.id).where(GateEntryModel.asn_id == AsnModel.id).exists(),
        )
    )


async def lock_packages(session, *, material_ids=None, material_codes=None):
    if not material_ids and not material_codes:
        return []
    query = (
        select(packages.c.material_id, packages.c.supplier_id, MaterialModel.material_code)
        .join(MaterialModel, MaterialModel.id == packages.c.material_id)
        .order_by(packages.c.material_id)
        .with_for_update(of=packages)
    )
    if material_ids is not None:
        query = query.where(packages.c.material_id.in_(material_ids))
    if material_codes is not None:
        query = query.where(func.upper(MaterialModel.material_code).in_(material_codes))
    return (await session.execute(query)).all()


async def validate_package_shipment(session, supplier_id, lines, *, current_asn_id=None):
    # Lock before checking claims so concurrent submissions cannot ship the same package.
    registered = await lock_packages(session, material_ids={material_id for material_id, _ in lines})
    for package in registered:
        quantities = [qty for material_id, qty in lines if material_id == package.material_id]
        if quantities != [1] or package.supplier_id != supplier_id:
            raise HTTPException(422, f"Package {package.material_code} must appear once on one vehicle with quantity 1.")
        claims = claimed_package_asns(package.material_id, supplier_id, package.material_code)
        if current_asn_id is not None:
            claims = claims.where(AsnModel.id != current_asn_id)
        reference = await session.scalar(claims.with_only_columns(AsnModel.asn_number).limit(1))
        if reference:
            raise HTTPException(409, f"Package {package.material_code} is already assigned to ASN {reference}.")
