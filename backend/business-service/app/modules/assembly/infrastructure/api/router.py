from __future__ import annotations

import base64
import binascii
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import logging
import re
from typing import Any, Dict, List, Literal, Optional
import uuid
from types import SimpleNamespace
from sqlalchemy.exc import IntegrityError

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import defer

from app.common.business_time import ist_today
from app.database.session import UnitOfWork, get_uow
from app.modules.assembly.infrastructure.finished_goods import allocate_fifo, stock_quantities, dispatch_priorities, enforce_dispatch_priority
from app.modules.assembly.infrastructure.persistence.models import (
    AssemblyFinishedGoodsModel,
    AssemblyFinishedGoodsAllocationModel,
    AssemblyOrderModel,
    AssemblyUnitModel,
    AssemblyProjectModel,
    AssemblyMaterialReceiptModel,
    AssemblyMaterialConsumptionModel,
    AssemblyMaterialConsumptionEventModel,
    AssemblyScrapModel,
    AssemblyQualityInspectionModel,
    AssemblyRoutingRevisionModel,
    BillOfMaterialsItemModel,
    BillOfMaterialsModel,
)
from app.modules.warehouse.infrastructure.persistence.models import WarehouseBinModel
from app.modules.storage.infrastructure.persistence.models import (
    InventoryLocationBalanceModel,
    InventoryMovementHistoryModel,
    PutawayMovementModel,
    PutawayTaskModel,
    StorageLocationModel,
)
from app.modules.receiving.infrastructure.persistence.models import (
    GrnModel,
    GrnBatchModel,
    GrnBatchQrModel,
    GrnLineModel,
)
from app.common.persistence.models import (
    AsnModel,
    MaterialModel,
    MaterialIssueModel,
    MaterialRequestItemModel,
    MaterialRequestModel,
    MaterialStockModel,
    NotificationModel,
    PickTaskModel,
    FinishedGoodsRequestModel,
)
from app.security.dependencies import CurrentUser, get_current_user
from app.modules.assembly.infrastructure.api.preassembly_qc import (
    ReceiptInspection, inspection_values, inspections, issued_components, latest_status, validate_results,
)
from app.modules.assembly.infrastructure.api.package_requisition import request_components
from app.common.material_identity import display_material_code, find_registered_material_qr, registered_package_for_code
from app.common.persistence.material_packages import identities
from app.modules.dispatch.infrastructure.persistence.models import DispatchModel, DispatchItemModel
from app.modules.gate.infrastructure.persistence.models import FinishedGoodsPickupGateVisitModel
from app.modules.gate.application.transport_validation import normalize_vehicle, validate_transport

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/assembly", tags=["assembly"])


def _assembly_unit_scope(user: Optional[CurrentUser]):
    """Return an engineer's assigned unit set, a legacy manager's unit, or None for facility scope."""
    if not user or not {role.upper() for role in user.roles}.intersection({"ASSEMBLY", "ASSEMBLY_MANAGER"}):
        return None
    account_role = str(user.raw_claims.get("account_role") or "").upper()
    if account_role == "SITE_MANAGER":
        return None
    if account_role == "SITE_ENGINEER":
        return set(str(code).strip().upper() for code in user.raw_claims.get("assigned_assembly_unit_codes", []) if str(code).strip())
    return str(user.raw_claims.get("assembly_unit_code") or "").strip().upper()


def _scope_assembly_orders(query, user: Optional[CurrentUser]):
    unit_code = _assembly_unit_scope(user)
    if unit_code is None:
        return query
    if isinstance(unit_code, set):
        return query.where(AssemblyOrderModel.assembly_unit_code.in_(unit_code)) if unit_code else query.where(AssemblyOrderModel.id.is_(None))
    if not unit_code:
        return query.where(AssemblyOrderModel.id.is_(None))
    return query.where(AssemblyOrderModel.assembly_unit_code == unit_code)


def _require_assembly_unit(order: Optional[AssemblyOrderModel], user: Optional[CurrentUser]) -> None:
    unit_code = _assembly_unit_scope(user)
    if isinstance(unit_code, set) and (not order or (order.assembly_unit_code or "").upper() not in unit_code):
        raise HTTPException(status_code=404, detail="Assembly order not found")
    if unit_code is not None and not isinstance(unit_code, set) and (not unit_code or not order or (order.assembly_unit_code or "").upper() != unit_code):
        # Use 404 so another unit's order cannot be enumerated by ID.
        raise HTTPException(status_code=404, detail="Assembly order not found")


class SupplierTransportEntryPayload(BaseModel):
    vehicle_number: str = Field(..., min_length=1)
    driver_name: str = Field(..., min_length=1)
    driver_contact: str = Field(..., min_length=1)


class SupplierFinishedGoodsDispatchRequestPayload(BaseModel):
    finished_goods_id: Optional[uuid.UUID] = None
    product_code: str = Field(..., min_length=1)
    product_name: str = Field(..., min_length=1)
    quantity: Decimal = Field(..., gt=0)
    uom: str = Field(default="PCS", min_length=1)
    vehicle_number: str = Field(..., min_length=1)
    driver_name: str = Field(..., min_length=1)
    driver_contact: str = Field(..., min_length=3)
    transport_entries: Optional[List[SupplierTransportEntryPayload]] = None
    expected_pickup_date: date
    remarks: Optional[str] = None

    @field_validator("expected_pickup_date", mode="before")
    @classmethod
    def validate_pickup_date_format(cls, value):
        if isinstance(value, datetime) or not isinstance(value, (str, date)):
            raise ValueError("Expected pickup date must be a calendar date (YYYY-MM-DD)")
        if isinstance(value, str) and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Expected pickup date must use YYYY-MM-DD")
        return value

    @field_validator("expected_pickup_date")
    @classmethod
    def validate_pickup_date_range(cls, value):
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
        if value < today:
            raise ValueError("Pickup date must be today or later")
        return value


class FinishedGoodsRequestFifoAllocationPayload(BaseModel):
    allocations: Optional[List[Dict[str, Any]]] = None
    exception_reason: Optional[str] = None


class FinishedGoodsPickScanPayload(BaseModel):
    qr_code: str = Field(..., min_length=3)
    quantity: Decimal = Field(..., gt=0)


@router.post("/supplier/finished-goods-dispatch-requests")
async def create_supplier_finished_goods_dispatch_request(
    payload: SupplierFinishedGoodsDispatchRequestPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    if not payload.finished_goods_id and "SUPPLIER" in {r.upper() for r in current_user.roles}:
        raise HTTPException(422, "Select a QC-approved FG for pickup")
    transport_payloads = payload.transport_entries
    if transport_payloads is not None and not transport_payloads:
        raise HTTPException(422, "At least one vehicle and driver entry is required.")
    raw_transport_entries = (
        [entry.model_dump() for entry in transport_payloads]
        if transport_payloads is not None
        else [{
            "vehicle_number": payload.vehicle_number,
            "driver_name": payload.driver_name,
            "driver_contact": payload.driver_contact,
        }]
    )
    transport_entries = []
    for entry in raw_transport_entries:
        vehicle_number, driver_name, driver_contact = validate_transport(
            entry["vehicle_number"], entry["driver_name"], entry["driver_contact"]
        )
        transport_entries.append({
            "vehicle_number": vehicle_number,
            "driver_name": driver_name,
            "driver_contact": driver_contact,
        })
    vehicle_number, driver_name, driver_contact = (
        transport_entries[0]["vehicle_number"],
        transport_entries[0]["driver_name"],
        transport_entries[0]["driver_contact"],
    )
    if payload.expected_pickup_date < datetime.now(timezone(timedelta(hours=5, minutes=30))).date():
        raise HTTPException(422, "Select today or a future pickup date.")
    if payload.quantity != payload.quantity.to_integral_value():
        raise HTTPException(422, "Dispatch quantity must be a whole number.")
    if not {r.upper() for r in current_user.roles}.intersection({"SUPPLIER", "ADMIN", "SUPERUSER"}):
        raise HTTPException(403, "Supplier access required")
    async with uow:
        selected_fg = None
        selected_fg_unit = None
        if payload.finished_goods_id:
            await require_section_schema(uow.session)
            selected_fg = await uow.session.scalar(select(AssemblyFinishedGoodsModel).where(AssemblyFinishedGoodsModel.id == payload.finished_goods_id).with_for_update())
            if not selected_fg:
                raise HTTPException(404, "Finished goods record not found")
            if selected_fg.status not in ("QC_APPROVED", "AVAILABLE"):
                raise HTTPException(409, "FG is not QC approved")
            selected_fg_unit = await uow.session.scalar(select(AssemblyOrderModel.assembly_unit_code).where(
                AssemblyOrderModel.id == selected_fg.assembly_order_id
            ))
            summary = await section_summary(uow.session, selected_fg.id)
            if len(summary["sections"]) != 8:
                raise HTTPException(409, "Assembly must create the eight transport sections before pickup registration")
            if not summary["remaining_sections"]:
                raise HTTPException(409, "No sections available")
            payload.product_code, payload.product_name = selected_fg.product_code, selected_fg.product_name
        now = datetime.now()
        year = now.strftime("%Y")
        prefix = f"FGD-{year}-"
        existing_numbers = await uow.session.execute(
            select(FinishedGoodsRequestModel.request_number).where(
                FinishedGoodsRequestModel.request_number.like(f"{prefix}%")
            )
        )
        used_numbers = {
            int(number.removeprefix(prefix))
            for number in existing_numbers.scalars().all()
            if number and number.removeprefix(prefix).isdigit()
        }
        sequence = 1
        while sequence in used_numbers:
            sequence += 1
        request_number = f"{prefix}{sequence:03d}"
        supplier_id = current_user.raw_claims.get("supplier_id") or current_user.subject
        row = FinishedGoodsRequestModel(
            section_fg_id=selected_fg.id if selected_fg else None,
            assembly_unit_code=selected_fg_unit,
            request_number=request_number, material_code=payload.product_code, material_name=payload.product_name,
            quantity=payload.quantity, uom=payload.uom, warehouse="ASSEMBLY", requested_by=current_user.username,
            department="SUPPLIER", priority="MEDIUM", required_date=payload.expected_pickup_date,
            requested_date=now.date(), remarks=payload.remarks, status="READY_FOR_PICKUP" if selected_fg else "PENDING_ASSEMBLY", supplier_id=str(supplier_id),
            supplier_name=current_user.username, vehicle_number=vehicle_number, driver_name=driver_name,
            driver_contact=driver_contact, transport_entries=transport_entries,
            expected_pickup_date=payload.expected_pickup_date,
        )
        uow.session.add(row)
        uow.session.add(NotificationModel(user_role="ASSEMBLY_MANAGER", title="Supplier FG dispatch request", message=f"{request_number} requests {payload.quantity:g} {payload.uom} of {payload.product_name}.", link="/assembly/dispatch"))
        if row.status == "READY_FOR_PICKUP":
            uow.session.add(NotificationModel(
                user_role="GATE_SECURITY",
                title="Finished-goods pickup request ready",
                message=f"{request_number} is ready for pickup. Register the assigned supplier vehicle at Gate Entry.",
                link="/gate/finished-goods-pickup",
            ))
        await uow.commit()
        return {"request_number": request_number, "status": row.status, "supplier_id": str(supplier_id)}


def _supplier_dispatch_state(request, dispatch, visits):
    """One backend classification for badges, filters and security completion."""
    visits = visits if isinstance(visits, list) else ([visits] if visits else [])
    planned = request.transport_entries or ([{
        "vehicle_number": request.vehicle_number,
        "driver_name": request.driver_name,
        "driver_contact": request.driver_contact,
    }] if request.vehicle_number else [])
    planned_vehicles = {
        "".join(char for char in str(entry.get("vehicle_number") or "").upper() if char.isalnum())
        for entry in planned
        if isinstance(entry, dict) and entry.get("vehicle_number")
    }
    exited_visits = [
        visit for visit in visits
        if visit.status == "CLOSED" and visit.exited_at and visit.exit_approved_by
    ]
    exited_vehicles = {
        "".join(char for char in str(visit.vehicle_number or "").upper() if char.isalnum())
        for visit in exited_visits
    }
    pickup_exit = bool(exited_visits) and (not planned_vehicles or planned_vehicles.issubset(exited_vehicles))
    dispatch_exit = bool(dispatch and dispatch.gate_exit_completed_at and dispatch.gate_exit_security_officer
                         and dispatch.gate_exit_vehicle_verified and dispatch.gate_exit_driver_verified
                         and dispatch.gate_exit_loaded_goods_verified)
    exited = pickup_exit or dispatch_exit
    raw = dispatch.status if dispatch else request.status
    cancelled = request.status == "CANCELLED" or raw == "CANCELLED"
    if exited:
        workflow_status, group = "COMPLETED", "COMPLETE"
    elif cancelled:
        workflow_status, group = "CANCELLED", "COMPLETE"
    elif raw in ("DISPATCHED", "GATE_OUT", "EXIT_COMPLETED", "COMPLETED", "CLOSED", "DELIVERED"):
        workflow_status, group = "AWAITING_GATE_EXIT", "2"
    elif raw in ("PACKED", "DISPATCH_READY", "ROUTE_ASSIGNED", "VEHICLE_ALLOCATED", "DRIVER_ALLOCATED",
                 "LOADING_STARTED", "LOADING_VERIFIED", "LOADED", "READY_FOR_GATE_EXIT"):
        workflow_status, group = raw, "2"
    elif raw in ("ALLOCATED", "STOCK_RESERVED", "PICKING_IN_PROGRESS", "PICKED", "PICKING_COMPLETED", "PACKING_IN_PROGRESS"):
        workflow_status, group = raw, "1"
    else:
        workflow_status, group = raw, "0"
    exit_time = max((visit.exited_at for visit in exited_visits), default=None) if pickup_exit else dispatch.gate_exit_completed_at if dispatch_exit else None
    return {"workflow_status": workflow_status, "processing_group": group,
            "gate_exit_confirmed": exited, "gate_exited_at": exit_time.isoformat() if exit_time else None}


@router.get("/supplier/finished-goods-dispatch-requests")
async def list_supplier_finished_goods_dispatch_requests(
    uow: UnitOfWork = Depends(get_uow), current_user: CurrentUser = Depends(get_current_user),
):
    async with uow:
        query = select(FinishedGoodsRequestModel)
        unit_scope = _assembly_unit_scope(current_user)
        if not any(role.upper() in {"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER", "GATE", "SECURITY", "GATE_SECURITY"} for role in current_user.roles):
            query = query.where(FinishedGoodsRequestModel.supplier_id == str(current_user.raw_claims.get("supplier_id") or current_user.subject))
        else:
            if isinstance(unit_scope, set):
                query = query.where(FinishedGoodsRequestModel.assembly_unit_code.in_(unit_scope)) if unit_scope else query.where(FinishedGoodsRequestModel.id.is_(None))
            elif isinstance(unit_scope, str):
                query = query.where(FinishedGoodsRequestModel.assembly_unit_code == unit_scope) if unit_scope else query.where(FinishedGoodsRequestModel.id.is_(None))
        rows = (await uow.session.execute(query.order_by(FinishedGoodsRequestModel.created_at, FinishedGoodsRequestModel.id))).scalars().all()
        if not rows:
            return []
        visits = (await uow.session.execute(select(FinishedGoodsPickupGateVisitModel))).scalars().all()
        visits_by_request = {}
        for visit in visits:
            visits_by_request.setdefault(str(visit.request_id), []).append(visit)
        dispatches = (await uow.session.execute(select(DispatchModel).where(DispatchModel.order_number.in_([r.request_number for r in rows])))).scalars().all()
        dispatch_by_number = {d.order_number: d for d in dispatches}
        allocated_rows = (await uow.session.execute(
            select(AssemblyFinishedGoodsAllocationModel, AssemblyFinishedGoodsModel, AssemblyOrderModel)
            .join(AssemblyFinishedGoodsModel, AssemblyFinishedGoodsModel.id == AssemblyFinishedGoodsAllocationModel.finished_goods_id)
            .join(AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id)
            .where(AssemblyFinishedGoodsAllocationModel.finished_goods_request_id.in_([r.id for r in rows]))
            .order_by(AssemblyFinishedGoodsModel.posted_at, AssemblyFinishedGoodsModel.id)
        )).all()
        scoped_allocations = [
            (allocation, fg, order) for allocation, fg, order in allocated_rows
            if not isinstance(unit_scope, set) or (order.assembly_unit_code or "").upper() in unit_scope
        ]
        section_fg_ids = {request.section_fg_id for request in rows if request.section_fg_id}
        section_orders = {}
        if section_fg_ids:
            section_query = select(AssemblyFinishedGoodsModel.id, AssemblyOrderModel).join(
                AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id
            ).where(AssemblyFinishedGoodsModel.id.in_(section_fg_ids))
            section_orders = dict((await uow.session.execute(_scope_assembly_orders(section_query, current_user))).all())
        linked_orders = {order.id: order for _, _, order in scoped_allocations}
        linked_orders.update({order.id: order for order in section_orders.values()})
        source_codes = await _order_source_material_codes(uow.session, linked_orders.values())
        allocations_by_request = {}
        for allocation, fg, order in scoped_allocations:
            allocations_by_request.setdefault(allocation.finished_goods_request_id, []).append({
                "finished_goods_id": str(fg.id), "batch_number": fg.batch_number,
                "dispatch_item_id": str(allocation.dispatch_item_id),
                "quantity": float(allocation.quantity), "qr_code": fg.qr_code,
                "status": allocation.status, "location_code": fg.location_code,
                "assembly_unit_code": order.assembly_unit_code,
                "source_package_codes": source_codes.get(order.id, []),
            })
        priorities = await dispatch_priorities(uow.session)
        # Rank the complete submission history, never just pending requests.
        # Completed/cancelled requests retain their place when other rows progress.
        history_ids = (await uow.session.execute(select(FinishedGoodsRequestModel.id).where(
            FinishedGoodsRequestModel.warehouse == "ASSEMBLY",
            FinishedGoodsRequestModel.department == "SUPPLIER",
        ).order_by(FinishedGoodsRequestModel.created_at, FinishedGoodsRequestModel.id))).scalars().all()
        original_priority = {identifier: rank for rank, identifier in enumerate(history_ids, 1)}
        results = []
        for r in rows:
            dispatch = dispatch_by_number.get(r.request_number)
            if isinstance(unit_scope, set) and dispatch and dispatch.assembly_unit_code != r.assembly_unit_code:
                dispatch = None
            request_visits = visits_by_request.get(str(r.id), [])
            active_visits = [visit for visit in request_visits if visit.status == "INSIDE_FACILITY"]
            active_visit = max(active_visits, key=lambda visit: visit.created_at) if active_visits else None
            latest_visit = max(request_visits, key=lambda visit: visit.created_at) if request_visits else None
            displayed_visit = active_visit or latest_visit
            workflow = _supplier_dispatch_state(r, dispatch, request_visits)
            section_order = section_orders.get(r.section_fg_id)
            allocated_batches = allocations_by_request.get(r.id, [])
            package_codes = source_codes.get(section_order.id, []) if section_order else sorted({
                code for batch in allocated_batches for code in batch["source_package_codes"]
            })
            results.append({"id": str(r.id), "request_number": r.request_number,
                "fg_id": str(r.section_fg_id) if r.section_fg_id else None,
                **(await section_summary(uow.session, r.section_fg_id) if r.section_fg_id else {}),
                "dispatch_number": r.request_number, "order_number": r.request_number,
                "assembly_unit_code": r.assembly_unit_code or (dispatch.assembly_unit_code if dispatch else None),
                "supplier_name": r.supplier_name, "product_code": r.material_code,
                "product_name": r.material_name, "quantity": float(r.quantity), "uom": r.uom,
                "items": [{"material_code": r.material_code, "material_name": r.material_name, "quantity_ordered": float(r.quantity), "uom": r.uom}],
                "vehicle_number": r.vehicle_number, "driver_name": r.driver_name, "driver_contact": r.driver_contact,
                "transport_entries": r.transport_entries or ([{
                    "vehicle_number": r.vehicle_number,
                    "driver_name": r.driver_name,
                    "driver_contact": r.driver_contact,
                }] if r.vehicle_number and r.driver_name and r.driver_contact else []),
                "expected_pickup_date": (r.expected_pickup_date or r.required_date).isoformat(), "status": r.status,
                "dispatch_id": str(dispatch.id) if dispatch else None, "dispatch_status": dispatch.status if dispatch else None,
                "allocated_batches": allocated_batches, "source_package_codes": package_codes,
                "gate_pass_number": displayed_visit.gate_pass_number if displayed_visit else None,
                "gate_pass_status": displayed_visit.status if displayed_visit else None,
                "gate_passes": [{
                    "gate_pass_number": visit.gate_pass_number,
                    "vehicle_number": visit.vehicle_number,
                    "driver_name": visit.driver_name,
                    "assembly_unit_code": visit.assembly_unit_code or r.assembly_unit_code,
                    "status": visit.status,
                    "arrived_at": visit.arrived_at.isoformat() if visit.arrived_at else None,
                    "exited_at": visit.exited_at.isoformat() if visit.exited_at else None,
                } for visit in request_visits],
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "requested_on": r.created_at.isoformat() if r.created_at else None,
                **priorities.get(r.id, {"priority_rank": None, "next_to_process": False, "allocation_eligible": False, "priority_reason": None}),
                "processing_priority_rank": priorities.get(r.id, {}).get("priority_rank"),
                "priority_rank": original_priority.get(r.id),
                **workflow})
        results.sort(key=lambda row: (row["priority_rank"] is None, row["priority_rank"] or 0, row["requested_on"] or "", row["id"]))
        return results


@router.post("/supplier/finished-goods-dispatch-requests/{request_id}/allocate-fifo")
async def allocate_supplier_finished_goods_fifo(
    request_id: str, payload: FinishedGoodsRequestFifoAllocationPayload = FinishedGoodsRequestFifoAllocationPayload(),
    uow: UnitOfWork = Depends(get_uow), current_user: CurrentUser = Depends(get_current_user),
):
    async with uow:
        try: request_uuid = uuid.UUID(request_id)
        except ValueError: raise HTTPException(400, "Invalid dispatch request identifier")
        actor_unit = _assembly_unit_scope(current_user)
        request_query = select(FinishedGoodsRequestModel).where(FinishedGoodsRequestModel.id == request_uuid)
        if isinstance(actor_unit, set):
            request_query = request_query.where(
                FinishedGoodsRequestModel.assembly_unit_code.in_(actor_unit),
                FinishedGoodsRequestModel.department == "SUPPLIER",
                FinishedGoodsRequestModel.warehouse == "ASSEMBLY",
            )
            if await uow.session.scalar(request_query) is None:
                raise HTTPException(404, "Finished-goods dispatch request not found")
        # Keep the shared lock order: priority queue, then the selected request.
        await enforce_dispatch_priority(uow.session, request_uuid, reveal_other_request=not isinstance(actor_unit, set))
        request = await uow.session.scalar(request_query.with_for_update().execution_options(populate_existing=True))
        if not request: raise HTTPException(404, "Finished-goods dispatch request not found")
        if actor_unit == "" or isinstance(actor_unit, set) and not actor_unit:
            raise HTTPException(403, "This Assembly Manager is not assigned to an assembly unit")
        if isinstance(actor_unit, set):
            if not request.assembly_unit_code or request.assembly_unit_code.upper() not in actor_unit:
                raise HTTPException(404, "Finished-goods dispatch request not found")
            actor_unit = request.assembly_unit_code.upper()
        if actor_unit and request.assembly_unit_code and request.assembly_unit_code != actor_unit:
            raise HTTPException(404, "Finished-goods dispatch request not found")
        if request.section_fg_id:
            raise HTTPException(409, "Use Assembly FG Loading for transport sections; FIFO stock allocation is not applicable")
        if actor_unit:
            request.assembly_unit_code = actor_unit
        if request.status not in ("PENDING_ASSEMBLY", "APPROVED", "ALLOCATED"):
            raise HTTPException(409, f"Request is already {request.status}")
        existing = (await uow.session.execute(select(AssemblyFinishedGoodsAllocationModel).where(AssemblyFinishedGoodsAllocationModel.finished_goods_request_id == request.id))).scalars().all()
        if existing:
            existing_units = set((await uow.session.scalars(
                select(AssemblyOrderModel.assembly_unit_code)
                .join(AssemblyFinishedGoodsModel, AssemblyFinishedGoodsModel.assembly_order_id == AssemblyOrderModel.id)
                .where(AssemblyFinishedGoodsModel.id.in_([allocation.finished_goods_id for allocation in existing]))
            )).all())
            existing_units.discard(None)
            if len(existing_units) > 1:
                raise HTTPException(409, "This pickup is allocated across multiple assembly units and cannot be assigned to one unit")
            allocated_unit = next(iter(existing_units), None)
            if allocated_unit and request.assembly_unit_code and allocated_unit != request.assembly_unit_code:
                raise HTTPException(409, "Allocated finished goods belong to a different assembly unit")
            request.assembly_unit_code = request.assembly_unit_code or allocated_unit
        linked_dispatch = (await uow.session.execute(select(DispatchModel).where(DispatchModel.order_number == request.request_number))).scalar_one_or_none()
        if not linked_dispatch:
            linked_dispatch = DispatchModel(id=uuid.uuid4(), dispatch_number=request.request_number, order_number=request.request_number, customer_name=request.supplier_name or "Supplier", warehouse_id="ASSEMBLY", dispatch_type="SUPPLIER_FINISHED_GOODS", assembly_unit_code=request.assembly_unit_code, status="STOCK_RESERVED", priority="Normal", notes=request.remarks)
            uow.session.add(linked_dispatch)
            linked_item = DispatchItemModel(id=uuid.uuid4(), dispatch_order_id=linked_dispatch.id, material_code=request.material_code, material_name=request.material_name, quantity_ordered=request.quantity, quantity_available=request.quantity, quantity_reserved=request.quantity, quantity_pending=0, uom=request.uom, status="RESERVED")
            uow.session.add(linked_item)
            await uow.session.flush()
            for allocation in existing:
                allocation.dispatch_order_id = linked_dispatch.id
                allocation.dispatch_item_id = linked_item.id
        else:
            if linked_dispatch.assembly_unit_code and request.assembly_unit_code and linked_dispatch.assembly_unit_code != request.assembly_unit_code:
                raise HTTPException(409, "Dispatch assembly unit does not match its finished-goods request")
            linked_dispatch.assembly_unit_code = linked_dispatch.assembly_unit_code or request.assembly_unit_code
            linked_item = (await uow.session.execute(select(DispatchItemModel).where(DispatchItemModel.dispatch_order_id == linked_dispatch.id))).scalars().first()
            if not linked_item:
                linked_item = DispatchItemModel(id=uuid.uuid4(), dispatch_order_id=linked_dispatch.id, material_code=request.material_code, material_name=request.material_name, quantity_ordered=request.quantity, quantity_available=request.quantity, quantity_reserved=request.quantity, quantity_pending=0, uom=request.uom, status="RESERVED")
                uow.session.add(linked_item)
        if request.status == "ALLOCATED":
            await uow.commit()
            finished_goods = (await uow.session.execute(select(AssemblyFinishedGoodsModel).where(AssemblyFinishedGoodsModel.id.in_([a.finished_goods_id for a in existing])))).scalars().all()
            qr_by_id = {fg.id: fg.qr_code for fg in finished_goods}
            return {"request_number": request.request_number, "status": request.status, "dispatch_number": linked_dispatch.dispatch_number, "dispatch_id": str(linked_dispatch.id), "allocated": [{"finished_goods_id": str(a.finished_goods_id), "quantity": float(a.quantity), "status": a.status, "qr_code": qr_by_id.get(a.finished_goods_id)} for a in existing], "fifo_enforced": True, "already_allocated": True}
        if request.status not in ("PENDING_ASSEMBLY", "APPROVED"): raise HTTPException(409, f"Request is already {request.status}")
        allocated = await allocate_fifo(
            uow.session, linked_dispatch.id, request.id,
            assembly_unit_code=request.assembly_unit_code,
        )
        request.status = "ALLOCATED"
        await uow.commit()
        return {"request_number": request.request_number, "status": request.status, "allocated": allocated, "fifo_enforced": True}


@router.post("/dispatch/{dispatch_id}/scan-finished-goods")
async def scan_allocated_finished_goods(
    dispatch_id: str, payload: FinishedGoodsPickScanPayload,
    uow: UnitOfWork = Depends(get_uow), current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    async with uow:
        try: dispatch_uuid = uuid.UUID(dispatch_id)
        except ValueError: raise HTTPException(400, "Invalid dispatch identifier")
        dispatch_unit = await uow.session.scalar(select(DispatchModel.assembly_unit_code).where(DispatchModel.id == dispatch_uuid))
        scope = _assembly_unit_scope(current_user)
        if isinstance(scope, set) and (dispatch_unit or "").upper() not in scope or isinstance(scope, str) and (not scope or (dispatch_unit or "").upper() != scope):
            raise HTTPException(404, "Dispatch order not found")
        fg = (await uow.session.execute(select(AssemblyFinishedGoodsModel).where(AssemblyFinishedGoodsModel.qr_code == payload.qr_code.strip()))).scalar_one_or_none()
        if not fg or fg.status not in ("QC_APPROVED", "AVAILABLE"): raise HTTPException(422, "QR is not a QC-approved finished-good batch")
        fg_unit = await uow.session.scalar(select(AssemblyOrderModel.assembly_unit_code).where(AssemblyOrderModel.id == fg.assembly_order_id))
        if isinstance(scope, set) and (fg_unit or "").upper() != (dispatch_unit or "").upper() or isinstance(scope, str) and scope and (fg_unit or "").upper() != scope:
            raise HTTPException(404, "Finished-good batch not found")
        allocation = (await uow.session.execute(select(AssemblyFinishedGoodsAllocationModel).where(AssemblyFinishedGoodsAllocationModel.dispatch_order_id == dispatch_uuid, AssemblyFinishedGoodsAllocationModel.finished_goods_id == fg.id, AssemblyFinishedGoodsAllocationModel.status.in_(["ALLOCATED", "LOADED"])))).scalar_one_or_none()
        if not allocation: raise HTTPException(422, "Finished-good batch is not allocated to this dispatch")
        if payload.quantity > allocation.quantity: raise HTTPException(422, "Scanned quantity exceeds the FIFO allocation")
        return {"status": "QR_VERIFIED", "dispatch_id": dispatch_id, "finished_goods_id": str(fg.id), "batch_number": fg.batch_number, "quantity_verified": float(payload.quantity), "location_code": fg.location_code}


def _calculate_progress(order: AssemblyOrderModel) -> float:
    """Calculate order progress percentage based on completed quantity or work steps."""
    if order.status in ("COMPLETED", "PACKED", "READY_FOR_DISPATCH", "DISPATCHED", "CLOSED"):
        return 100.0
    if order.planned_quantity and order.planned_quantity > Decimal("0"):
        qty_progress = float(order.completed_quantity / order.planned_quantity * 100)
        if qty_progress > 0:
            return round(qty_progress, 1)

    steps = order.assembly_steps or []
    if steps:
        completed = sum(1 for s in steps if isinstance(s, dict) and s.get("status") in ("COMPLETED", "DONE", "PASSED"))
        return round((completed / len(steps)) * 100, 1)

    return 0.0


def _serialize_order(order: AssemblyOrderModel) -> Dict[str, Any]:
    return {
        "id": str(order.id),
        "order_number": order.order_number,
        "assembly_unit_code": order.assembly_unit_code,
        "product_code": order.product_code or "",
        "product_name": order.product_name,
        "bom_id": str(order.bom_id) if order.bom_id else None,
        "bom_number": order.bom_number or "",
        "target_quantity": float(order.planned_quantity),
        "planned_quantity": float(order.planned_quantity),
        "completed_quantity": float(order.completed_quantity),
        "rejected_quantity": float(order.rejected_quantity),
        "uom": order.uom or "PCS",
        "required_date": order.required_date.isoformat() if order.required_date else None,
        "assembly_line": order.assigned_line,
        "assigned_line": order.assigned_line,
        "assigned_operator": order.assigned_operator,
        "priority": order.priority,
        "status": order.status,
        "notes": order.notes,
        "progress": _calculate_progress(order),
        "items": order.items or [],
        "assembly_steps": order.assembly_steps or [],
        "created_by": order.created_by,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "started_at": order.started_at.isoformat() if order.started_at else None,
        "completed_at": order.completed_at.isoformat() if order.completed_at else None,
        "updated_at": order.updated_at.isoformat() if order.updated_at else None,
    }


# ==============================================================================
# 1. DASHBOARD
# ==============================================================================
def _group_material_lines(lines):
    """One receipt line per material; repeated BOM/pick lines remain additive."""
    grouped = {}
    for line in lines or []:
        row = dict(line)
        code = str(row.get("material_code", "")).strip()
        key = code.casefold()
        if key not in grouped:
            grouped[key] = {**row, "material_code": code}
            continue
        target = grouped[key]
        if str(target.get("uom", "PCS")).upper() != str(row.get("uom", "PCS")).upper():
            raise HTTPException(422, f"Conflicting units for material {code}. Correct the request before receiving.")
        for field in ("quantity", "required_quantity", "requested_quantity", "issued_quantity", "received_quantity", "quantity_per_unit"):
            if field in row:
                target[field] = float(Decimal(str(target.get(field, 0) or 0)) + Decimal(str(row[field] or 0)))
    return list(grouped.values())


def _group_request_items(items):
    return [SimpleNamespace(**row) for row in _group_material_lines([
        {"id": item.id, "material_code": item.material_code, "material_name": item.material_name,
         "quantity": item.quantity, "uom": item.uom} for item in items
    ])]


def _material_fulfillment(material_code: str, required, order_items, issue_items) -> dict:
    code = material_code.casefold()
    item = next((row for row in _group_material_lines(order_items) if isinstance(row, dict) and str(row.get("material_code", "")).casefold() == code), {})
    matches = [row for row in (issue_items or []) if isinstance(row, dict) and str(row.get("material_code", "")).casefold() == code]
    issued = item.get("issued_quantity")
    if matches and all(row.get("issued_quantity") is not None for row in matches):
        issued = sum(float(row["issued_quantity"]) for row in matches)
    received = float(item.get("received_quantity", 0) or 0)
    return {"required_quantity": float(required), "issued_quantity": float(issued) if issued is not None else None,
            "received_quantity": received, "shortage": max(0.0, float(required) - received)}


def _request_display_status(status: str, order, issued: bool = False) -> str:
    if status in ("CANCELLED", "REJECTED"):
        return status
    if order and order.material_received_at:
        return "RECEIVED"
    if status == "RECEIVED":
        return status
    return "ISSUED" if issued else status


def _qc_status_group(status: str, rework=0, held=0) -> str:
    key = (status or "PENDING_INSPECTION").upper()
    if key == "PARTIALLY_APPROVED":
        return "REWORK" if rework > 0 else "HELD" if held > 0 else "PARTIALLY_APPROVED"
    return {"QC_APPROVED": "PASSED", "REJECTED": "FAILED", "PENDING": "PENDING_INSPECTION",
            "REWORK_REQUIRED": "REWORK"}.get(key, key)


async def _rejected_order_ids(session, orders):
    """Read the linked request so historical rejections also show correctly."""
    request_ids = [o.material_request_id for o in orders if o.material_request_id]
    if not request_ids:
        return set()
    rejected = set((await session.scalars(
        select(MaterialRequestModel.id).where(
            MaterialRequestModel.id.in_(request_ids), MaterialRequestModel.status == "REJECTED"
        )
    )).all())
    return {o.id for o in orders if o.material_request_id in rejected}


def _dashboard_material_supply(item: dict, warehouse_available: float, receipt_confirmed: bool = False) -> tuple[float, float, float]:
    """Use actual fulfillment instead of the shortage snapshot taken at creation."""
    required = float(item.get("required_quantity", item.get("quantity", 0)) or 0)
    if receipt_confirmed or item.get("status") == "RECEIVED" or float(item.get("received_quantity", 0) or 0) > 0:
        # A physical receipt is authoritative, including a reported zero receipt.
        available = float(item.get("received_quantity", 0) or 0)
    else:
        available = float(item.get("issued_quantity", 0) or 0) + warehouse_available
    return required, available, max(0.0, required - available)


@router.get("/dashboard")
async def get_assembly_dashboard(
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Get live Assembly Dashboard data aggregated directly from PostgreSQL:
    - 5 Top KPI Cards (Open Orders, Material Pending, In Production, QC Pending, Completed Today)
    - Active Orders List
    - Needs Attention alerts (Material Shortages, Waiting for Material, Production Issues, QC Fails)
    - Recent Activity timeline
    """
    async with uow:
        # Fetch all orders
        res = await uow.session.execute(_scope_assembly_orders(
            select(AssemblyOrderModel).order_by(AssemblyOrderModel.created_at.desc()), current_user
        ))
        orders = list(res.scalars().all())
        source_codes = await _order_source_material_codes(uow.session, orders)
        rejected_order_ids = await _rejected_order_ids(uow.session, orders)

        # Load current stock once; order.items availability is a creation-time snapshot.
        material_codes = {
            str(item.get("material_code", "")).lower()
            for order in orders
            if (order.status or "").upper() in ("PLANNED", "MATERIAL_PENDING", "MATERIAL_REQUESTED")
            for item in (order.items or [])
            if isinstance(item, dict) and item.get("material_code")
        }
        stock_by_material = {}
        if material_codes:
            stock_rows = await uow.session.execute(
                select(
                    func.lower(InventoryLocationBalanceModel.material_code),
                    func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")),
                )
                .where(func.lower(InventoryLocationBalanceModel.material_code).in_(material_codes))
                .group_by(func.lower(InventoryLocationBalanceModel.material_code))
            )
            stock_by_material = {code: float(quantity) for code, quantity in stock_rows.all()}

        today = ist_today()

        open_orders = 0
        material_pending = 0
        in_production = 0
        qc_pending = 0
        completed_today = 0

        active_orders = []
        needs_attention = []
        recent_activity = []

        for o in orders:
            st = "REJECTED" if o.id in rejected_order_ids else (o.status or "").upper()

            # KPI calculations
            is_terminal = st in ("COMPLETED", "PACKED", "READY_FOR_DISPATCH", "DISPATCHED", "CLOSED")
            if not is_terminal and st not in ("REJECTED", "CANCELLED"):
                open_orders += 1

            if st in ("PLANNED", "MATERIAL_PENDING", "MATERIAL_REQUESTED"):
                material_pending += 1
            elif st in ("IN_PRODUCTION", "IN-PROGRESS", "RUNNING"):
                in_production += 1
            elif st in ("QC_PENDING", "QUALITY_PENDING"):
                qc_pending += 1

            # Check if completed today
            comp_date = None
            if o.completed_at:
                comp_date = o.completed_at.date()
            elif o.updated_at and is_terminal:
                comp_date = o.updated_at.date()
            if comp_date == today and is_terminal:
                completed_today += 1

            # Active orders table (exclude DISPATCHED and CLOSED)
            if st not in ("DISPATCHED", "CLOSED"):
                active_orders.append({**_serialize_order(o), "status": st, "source_package_codes": source_codes.get(o.id, [])})

            # Needs Attention analysis
            # 1. Check material shortage in items
            for itm in (o.items or []):
                if isinstance(itm, dict) and not is_terminal and st not in ("CANCELLED", "REJECTED"):
                    # Ready/running legacy orders without receipt quantities must not
                    # resurrect their original warehouse-shortage snapshot.
                    if st not in ("PLANNED", "MATERIAL_PENDING", "MATERIAL_REQUESTED") and not o.material_received_at and itm.get("status") != "RECEIVED" and not float(itm.get("received_quantity", 0) or 0):
                        continue
                    req_qty, avail_qty, shortage_qty = _dashboard_material_supply(
                        itm, stock_by_material.get(str(itm.get("material_code", "")).lower(), 0.0),
                        receipt_confirmed=bool(o.material_received_at),
                    )
                    if shortage_qty > 0:
                        needs_attention.append({
                            "id": f"shortage-{o.order_number}-{itm.get('material_code')}",
                            "order_number": o.order_number,
                            "product_name": o.product_name,
                            "type": "Material Shortage",
                            "severity": "CRITICAL",
                            "item_name": itm.get("material_name") or itm.get("material_code"),
                            "required": req_qty,
                            "available": avail_qty,
                            "shortage": shortage_qty,
                            "uom": itm.get("uom", "PCS"),
                            "message": f"{itm.get('material_name') or itm.get('material_code')}: Shortage of {shortage_qty:g} {itm.get('uom', 'PCS')}",
                        })

            # 2. Waiting for material
            if st in ("MATERIAL_PENDING", "PLANNED", "MATERIAL_REQUESTED") and not any(n["order_number"] == o.order_number for n in needs_attention):
                needs_attention.append({
                    "id": f"mat-pend-{o.order_number}",
                    "order_number": o.order_number,
                    "product_name": o.product_name,
                    "type": "Waiting for Material",
                    "severity": "WARNING",
                    "message": "Order is planned and awaiting material requisition from warehouse.",
                })

            # 3. QC Failed or Rework required
            if not is_terminal and (st in ("REWORK", "REWORK_REQUIRED", "QC_FAILED") or (o.rejected_quantity and o.rejected_quantity > 0)):
                needs_attention.append({
                    "id": f"rework-{o.order_number}",
                    "order_number": o.order_number,
                    "product_name": o.product_name,
                    "type": "Rework Required" if st in ("REWORK", "REWORK_REQUIRED") else "QC Failed",
                    "severity": "CRITICAL",
                    "message": f"Rejected quantity: {float(o.rejected_quantity):g} {o.uom}. Quality inspection flagged defect.",
                })

            # Activity feed entries
            if o.created_at:
                recent_activity.append({
                    "id": f"act-created-{o.id}",
                    "order_number": o.order_number,
                    "action": "Assembly Order Created",
                    "description": f"Order {o.order_number} for {float(o.planned_quantity):g} {o.uom or 'PCS'} of {o.product_name} created.",
                    "user": o.created_by or "System",
                    "timestamp": o.created_at.isoformat(),
                })
            if o.started_at:
                recent_activity.append({
                    "id": f"act-started-{o.id}",
                    "order_number": o.order_number,
                    "action": "Production Started",
                    "description": f"Production commenced for {o.order_number}.",
                    "user": o.assigned_operator or o.created_by or "System",
                    "timestamp": o.started_at.isoformat(),
                })
            if o.completed_at:
                recent_activity.append({
                    "id": f"act-comp-{o.id}",
                    "order_number": o.order_number,
                    "action": "Production Completed",
                    "description": f"Production completed for {o.order_number} ({float(o.completed_quantity):g} units).",
                    "user": o.assigned_operator or o.created_by or "System",
                    "timestamp": o.completed_at.isoformat(),
                })

        # Sort activity by timestamp desc, limit to 15
        recent_activity.sort(key=lambda x: x["timestamp"], reverse=True)

        return {
            "assembly_unit": sorted(_assembly_unit_scope(current_user)) if isinstance(_assembly_unit_scope(current_user), set) else _assembly_unit_scope(current_user),
            "kpis": {
                "open_orders": open_orders,
                "material_pending": material_pending,
                "in_production": in_production,
                "qc_pending": qc_pending,
                "completed_today": completed_today,
            },
            "active_orders": active_orders[:15],
            "needs_attention": needs_attention[:10],
            "recent_activity": recent_activity[:15],
        }


# ==============================================================================
# 2. MASTER DATA (PRODUCTS & LINES)
# ==============================================================================
@router.get("/products")
async def list_assembly_products(
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Get manufacturable products from Product Master / Bill of Materials in PostgreSQL.
    """
    async with uow:
        # The request form must expose only active, component-backed products.
        # Raw-material master records are not manufacturable products.
        res = await uow.session.execute(
            select(BillOfMaterialsModel)
            .where(func.upper(func.trim(BillOfMaterialsModel.status)) == "ACTIVE")
            .order_by(BillOfMaterialsModel.product_name)
        )
        boms = res.scalars().all()

        products = []
        seen_codes = set()
        for b in boms:
            item_count = await uow.session.scalar(
                select(func.count(BillOfMaterialsItemModel.id)).where(
                    BillOfMaterialsItemModel.bom_id == b.id
                )
            )
            if not item_count:
                continue
            product_code = b.product_code or b.bom_number
            if not product_code or product_code in seen_codes:
                continue
            seen_codes.add(product_code)
            products.append({
                "id": str(b.id),
                "product_code": product_code,
                "product_name": b.product_name,
                "bom_number": b.bom_number,
                "description": b.description or "",
                "uom": "PCS",
            })
        return products


@router.get("/available-materials")
async def list_assembly_available_materials(
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
) -> list[dict]:
    """
    Returns only active raw materials that currently have available stock in the warehouse
    (available_quantity > 0) so Assembly can only add and request in-stock materials for BOM.
    """
    async with uow:
        # Fetch active materials
        mat_res = await uow.session.execute(
            select(MaterialModel)
            .where(func.upper(MaterialModel.status) == "ACTIVE")
            .order_by(MaterialModel.material_name)
        )
        materials = mat_res.scalars().all()

        # Fetch available stock by material code from MaterialStockModel
        stock_res = await uow.session.execute(
            select(
                MaterialStockModel.material_code,
                func.coalesce(func.sum(MaterialStockModel.available_quantity), Decimal("0"))
            )
            .group_by(MaterialStockModel.material_code)
        )
        stock_map = {row[0]: float(row[1]) for row in stock_res.all()}

        # Rack/location balances are the physical source used by warehouse picking.
        # Use aggregate material stock only for materials without location records;
        # taking max() can expose stale aggregate quantities after a rack is empty.
        loc_res = await uow.session.execute(
            select(
                InventoryLocationBalanceModel.material_code,
                func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0"))
            )
            .group_by(InventoryLocationBalanceModel.material_code)
        )
        loc_map = {row[0]: float(row[1]) for row in loc_res.all()}

        available_materials = []
        for m in materials:
            m_code = m.material_code
            avail_stock = loc_map[m_code] if m_code in loc_map else stock_map.get(m_code, 0.0)
            if avail_stock > 0:
                available_materials.append({
                    "id": str(m.id),
                    "code": m.material_code,
                    "name": m.material_name,
                    "category": m.category,
                    "description": m.description or "",
                    "uom": m.base_uom or "PCS",
                    "status": m.status,
                    "available_quantity": avail_stock,
                })
        return available_materials


class CreateBOMComponentPayload(BaseModel):
    material_code: str
    material_name: str
    quantity_per_unit: float = 1.0
    uom: str = "PCS"


class CreateProductPayload(BaseModel):
    product_name: str
    product_code: Optional[str] = None
    description: Optional[str] = None
    components: Optional[List[CreateBOMComponentPayload]] = None


@router.post("/products", status_code=status.HTTP_201_CREATED)
async def create_assembly_product(
    payload: CreateProductPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Register a new manufacturable product and its Bill of Materials (BOM) in PostgreSQL.
    """
    if current_user and current_user.raw_claims.get("account_role") == "SITE_ENGINEER":
        raise HTTPException(403, "Product and BOM administration is outside Site Engineer scope")
    async with uow:
        clean_name = " ".join(payload.product_name.split())
        if not clean_name:
            raise HTTPException(status_code=400, detail="Product name is required.")

        clean_code = (payload.product_code or "").strip().upper()
        if not clean_code or clean_code == "AUTO":
            words = [w for w in re.split(r'[\s_\-]+', clean_name) if w]
            if len(words) >= 2:
                prefix = "".join(w[0].upper() for w in words[:3])
            elif words:
                prefix = words[0][:4].upper()
            else:
                prefix = "PRD"
            prefix = re.sub(r'[^A-Z0-9]', '', prefix) or "PRD"

            for s in range(1, 1000):
                candidate = f"FG-{prefix}-{s:03d}"
                exists_check = await uow.session.execute(
                    select(BillOfMaterialsModel.id).where(BillOfMaterialsModel.product_code == candidate)
                )
                if not exists_check.scalars().first():
                    clean_code = candidate
                    break
            if not clean_code or clean_code == "AUTO":
                clean_code = f"FG-{prefix}-{uuid.uuid4().hex[:4].upper()}"

        # Keep this duplicate check portable. ``regexp_replace`` is available in
        # PostgreSQL but not SQLite, which is also a supported local database.
        # Product names are normalized in Python so repeated whitespace and case
        # differences are handled consistently by both database engines.
        existing_code = await uow.session.scalar(
            select(BillOfMaterialsModel.id).where(
                BillOfMaterialsModel.product_code == clean_code
            )
        )
        product_names = ()
        if existing_code is None:
            product_names = (
                await uow.session.scalars(select(BillOfMaterialsModel.product_name))
            ).all()
        normalized_name = clean_name.casefold()
        existing_name = any(
            " ".join((name or "").split()).casefold() == normalized_name
            for name in product_names
        )
        if existing_code is not None or existing_name:
            raise HTTPException(
                status_code=400,
                detail=f"A product with code '{clean_code}' or name '{clean_name}' already exists."
            )

        date_str = datetime.now().strftime("%Y%m%d")
        seq_res = await uow.session.execute(
            select(func.count(BillOfMaterialsModel.id)).where(
                BillOfMaterialsModel.bom_number.like(f"BOM-{date_str}-%")
            )
        )
        count_seq = (seq_res.scalar() or 0) + 1
        bom_number = f"BOM-{date_str}-{count_seq:04d}"

        user_name = current_user.username if current_user and current_user.username else "Assembly Planner"

        bom = BillOfMaterialsModel(
            id=uuid.uuid4(),
            bom_number=bom_number,
            product_code=clean_code,
            product_name=clean_name,
            description=payload.description or f"BOM for {clean_name}",
            status="ACTIVE",
            created_by=user_name,
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        uow.session.add(bom)

        if not payload.components:
            raise HTTPException(status_code=400, detail="At least one BOM component is required.")
        items_to_add = payload.components

        for itm in items_to_add:
            if not itm.material_code.strip() or not itm.material_name.strip() or itm.quantity_per_unit <= 0 or not (itm.uom or "").strip():
                raise HTTPException(status_code=400, detail="Each BOM component requires a material, positive quantity, and UOM.")
            
            # Section rule: In Bill of Materials, only available materials should be allowed for assembly
            clean_mat_code = itm.material_code.strip()
            stock_res = await uow.session.execute(
                select(func.coalesce(func.sum(MaterialStockModel.available_quantity), Decimal("0")))
                .where(MaterialStockModel.material_code == clean_mat_code)
            )
            avail_stock = float(stock_res.scalar() or Decimal("0"))
            if avail_stock <= 0:
                loc_res = await uow.session.execute(
                    select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
                    .where(InventoryLocationBalanceModel.material_code == clean_mat_code)
                )
                avail_stock = float(loc_res.scalar() or Decimal("0"))
            if avail_stock <= 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Material '{clean_mat_code}' has no available stock in warehouse. Only available materials can be added to the Bill of Materials."
                )
            required_per_product = Decimal(str(itm.quantity_per_unit))
            if required_per_product > Decimal(str(avail_stock)):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Insufficient warehouse stock for '{clean_mat_code}': "
                        f"BOM requires {required_per_product} {itm.uom}, "
                        f"but only {avail_stock} is available."
                    ),
                )

            bom_item = BillOfMaterialsItemModel(
                id=uuid.uuid4(),
                bom_id=bom.id,
                material_code=clean_mat_code,
                material_name=itm.material_name.strip(),
                quantity_per_unit=required_per_product,
                uom=itm.uom or "PCS",
                created_at=datetime.now(),
            )
            uow.session.add(bom_item)

        await uow.commit()

        return {
            "id": str(bom.id),
            "product_code": bom.product_code,
            "product_name": bom.product_name,
            "bom_number": bom.bom_number,
            "description": bom.description,
            "uom": "PCS",
            "message": f"Product '{bom.product_name}' registered successfully with BOM {bom.bom_number}."
        }


class AddProductBomMaterialPayload(BaseModel):
    material_code: str = Field(min_length=1, max_length=64)
    quantity_per_unit: Decimal = Field(gt=0, max_digits=18, decimal_places=4)


@router.post("/products/{product_code}/bom/materials", status_code=201)
async def add_product_bom_material(product_code: str, payload: AddProductBomMaterialPayload,
    uow: UnitOfWork = Depends(get_uow), current_user: CurrentUser = Depends(get_current_user)):
    if not {role.upper() for role in (current_user.roles or [])}.intersection({"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER"}):
        raise HTTPException(403, "Only Assembly managers can update product BOM components")
    if current_user.raw_claims.get("account_role") == "SITE_ENGINEER":
        raise HTTPException(403, "Product BOM administration is outside Site Engineer scope")
    bom = await uow.session.scalar(select(BillOfMaterialsModel).where(
        func.upper(BillOfMaterialsModel.product_code) == product_code.strip().upper(),
        func.upper(BillOfMaterialsModel.status) == "ACTIVE").with_for_update())
    if bom is None:
        raise HTTPException(404, "No active BOM found for this product")
    material = await uow.session.scalar(select(MaterialModel).where(
        func.upper(MaterialModel.material_code) == payload.material_code.strip().upper(),
        func.upper(MaterialModel.status) == "ACTIVE"))
    if material is None:
        raise HTTPException(422, "Select an active raw material from the material master")
    
    # Check live warehouse stock availability
    stock_res = await uow.session.execute(
        select(func.coalesce(func.sum(MaterialStockModel.available_quantity), Decimal("0")))
        .where(MaterialStockModel.material_code == material.material_code)
    )
    avail_stock = float(stock_res.scalar() or Decimal("0"))
    if avail_stock <= 0:
        loc_res = await uow.session.execute(
            select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
            .where(InventoryLocationBalanceModel.material_code == material.material_code)
        )
        avail_stock = float(loc_res.scalar() or Decimal("0"))
    if avail_stock <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"Material '{material.material_code}' is currently unavailable in warehouse stock. Only available materials can be added to the BOM."
        )

    existing = await uow.session.scalar(select(BillOfMaterialsItemModel.id).where(
        BillOfMaterialsItemModel.bom_id == bom.id,
        func.upper(BillOfMaterialsItemModel.material_code) == material.material_code.upper()))
    if existing:
        raise HTTPException(409, "This material is already in the product BOM")
    item = BillOfMaterialsItemModel(bom_id=bom.id, material_id=material.id,
        material_code=material.material_code, material_name=material.material_name,
        quantity_per_unit=payload.quantity_per_unit, uom=material.base_uom,
        notes=f"Added by {current_user.username}")
    uow.session.add(item)
    bom.updated_at = datetime.now()
    await uow.session.flush()
    return {"material_code": item.material_code, "quantity_per_unit": float(item.quantity_per_unit), "uom": item.uom}


@router.put("/products/{product_code}/bom/materials")
async def update_product_bom_material(product_code: str, payload: AddProductBomMaterialPayload,
    uow: UnitOfWork = Depends(get_uow), current_user: CurrentUser = Depends(get_current_user)):
    if not {role.upper() for role in (current_user.roles or [])}.intersection({"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER"}):
        raise HTTPException(403, "Only Assembly managers can update product BOM components")
    if current_user.raw_claims.get("account_role") == "SITE_ENGINEER":
        raise HTTPException(403, "Product BOM administration is outside Site Engineer scope")
    bom = await uow.session.scalar(select(BillOfMaterialsModel).where(
        func.upper(BillOfMaterialsModel.product_code) == product_code.strip().upper(),
        func.upper(BillOfMaterialsModel.status) == "ACTIVE").with_for_update())
    if bom is None:
        raise HTTPException(404, "No active BOM found for this product")
    item = await uow.session.scalar(select(BillOfMaterialsItemModel).where(
        BillOfMaterialsItemModel.bom_id == bom.id,
        func.upper(BillOfMaterialsItemModel.material_code) == payload.material_code.strip().upper()))
    if item is None:
        raise HTTPException(404, "Material not found in this product BOM")
    item.quantity_per_unit = payload.quantity_per_unit
    bom.updated_at = datetime.now()
    await uow.session.flush()
    return {"material_code": item.material_code, "quantity_per_unit": float(item.quantity_per_unit), "uom": item.uom}


@router.get("/products/{product_code}/bom")
async def get_product_bom(
    product_code: str,
    quantity: float = Query(1.0, gt=0, description="Quantity to calculate BOM requirements for"),
    available_only: bool = Query(False, description="Filter to only available materials in warehouse"),
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Get active BOM for a product and calculate required materials for a given quantity.
    Queries live warehouse availability for each component.
    """
    bom_query = select(BillOfMaterialsModel).where(
        or_(
            BillOfMaterialsModel.product_code == product_code,
            BillOfMaterialsModel.product_name == product_code,
        )
    )
    res_bom = await uow.session.execute(bom_query)
    bom = res_bom.scalars().first()

    if not bom:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No active Bill of Materials found for product: '{product_code}'.",
        )

    items_res = await uow.session.execute(
        select(BillOfMaterialsItemModel)
        .where(BillOfMaterialsItemModel.bom_id == bom.id)
        .order_by(BillOfMaterialsItemModel.created_at)
    )
    bom_items = items_res.scalars().all()

    qty_dec = Decimal(str(quantity))
    calculated_materials = []
    shortage_count = 0
    available_count = 0

    for bi in bom_items:
        req_qty = float(qty_dec * Decimal(str(bi.quantity_per_unit)))
        stock_res = await uow.session.execute(
            select(func.coalesce(func.sum(MaterialStockModel.available_quantity), Decimal("0")))
            .where(MaterialStockModel.material_code == bi.material_code)
        )
        avail_stock = float(stock_res.scalar() or Decimal("0"))
        if avail_stock <= 0:
            loc_res = await uow.session.execute(
                select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
                .where(InventoryLocationBalanceModel.material_code == bi.material_code)
            )
            avail_stock = float(loc_res.scalar() or Decimal("0"))

        shortage = max(0.0, req_qty - avail_stock)
        item_status = "AVAILABLE" if avail_stock >= req_qty else "SHORTAGE"

        if item_status == "SHORTAGE":
            shortage_count += 1
        else:
            available_count += 1

        calculated_materials.append({
            "material_code": bi.material_code,
            "material_name": bi.material_name,
            "quantity_per_unit": float(bi.quantity_per_unit),
            "required_quantity": req_qty,
            "available_quantity": avail_stock,
            "shortage": shortage,
            "uom": bi.uom or "PCS",
            "status": item_status,
        })

    if available_only:
        calculated_materials = [m for m in calculated_materials if m["available_quantity"] > 0]

    return {
        "product_code": bom.product_code,
        "product_name": bom.product_name,
        "bom_number": bom.bom_number,
        "target_quantity": quantity,
        "uom": "PCS",
        "summary": {
            "total_components": len(calculated_materials),
            "available_components": available_count,
            "shortage_components": shortage_count,
            "has_shortage": shortage_count > 0,
        },
        "materials": calculated_materials,
    }


# ==============================================================================
# 5. ASSEMBLY MATERIAL REQUESTS (WAREHOUSE INTEGRATION)
# ==============================================================================
class CreateAssemblyMaterialRequestPayload(BaseModel):
    product_code: str
    target_quantity: Decimal = Field(..., gt=0, description="Quantity must be greater than 0")
    required_date: date
    remarks: Optional[str] = None
    priority: str = Field(default="NORMAL")
    assembly_line: Optional[str] = "LINE-01"
    order_id: Optional[str] = None
    assembly_unit_code: Optional[str] = Field(default=None, max_length=64)
    component_qrs: list[str] | None = Field(default=None, min_length=1, max_length=1000)

    @field_validator("required_date")
    @classmethod
    def validate_required_date(cls, value: date) -> date:
        if value < ist_today():
            raise ValueError("Required completion date must be today or later.")
        return value


@router.get("/package-components")
async def list_package_components(
    type: Literal["DG", "AE"], uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    if not set(current_user.roles).intersection({"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER", "SUPER_ADMIN"}):
        raise HTTPException(403, "Assembly material access is required.")
    return await request_components(uow.session, type)


@router.post("/material-requests", status_code=status.HTTP_201_CREATED)
async def create_assembly_material_request(
    payload: CreateAssemblyMaterialRequestPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 1: Create a real Raw Material Request for Assembly production:
    1. Loads active Product BOM and validates component items.
    2. Calculates required materials using the production target quantity.
    3. Either links to existing AssemblyOrder (if payload.order_id provided) or generates a new AssemblyOrder.
    4. Generates unique sequential MR-YYYY-XXXXXX number.
    5. Inserts real MaterialRequestModel and MaterialRequestItemModel records into PostgreSQL.
    6. Updates AssemblyOrder with material_request_id, request_number, and status 'MATERIAL_PENDING'.
    7. Atomically commits in PostgreSQL so Warehouse sees the real requisition.
    """
    async with uow:
        unit_code = _assembly_unit_scope(current_user)
        if unit_code == "" or isinstance(unit_code, set) and not unit_code:
            raise HTTPException(status_code=403, detail="No active assembly units are assigned to your account")
        requested_unit = (payload.assembly_unit_code or "").strip().upper()
        if isinstance(unit_code, set) and requested_unit not in unit_code:
            raise HTTPException(status_code=404, detail="Assembly unit is outside your assignments")
        if isinstance(unit_code, str) and unit_code and requested_unit and requested_unit != unit_code:
            raise HTTPException(status_code=404, detail="Assembly unit is outside your assignment")
        if requested_unit:
            selected_unit = await uow.session.scalar(select(AssemblyUnitModel.id).where(
                func.upper(AssemblyUnitModel.unit_code) == requested_unit,
                AssemblyUnitModel.status == "ACTIVE", AssemblyUnitModel.project_id.is_not(None)))
            if selected_unit is None:
                raise HTTPException(status_code=422, detail="Select an active unit linked to a project")
        if isinstance(unit_code, set):
            unit_code = requested_unit
        elif isinstance(unit_code, str) and unit_code:
            unit_code = unit_code
        else:
            unit_code = requested_unit or None
        selected_qrs = payload.component_qrs
        warehouse_id = "WH-01"
        template_request = selected_qrs is not None
        if template_request:
            if not current_user or current_user.raw_claims.get("account_role") == "SITE_MANAGER" or not set(
                current_user.roles
            ).intersection({"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER", "SUPER_ADMIN"}):
                raise HTTPException(403, "Assembly material request access is required.")
            if payload.product_code not in {"DG", "AE"} or payload.target_quantity != 1 or payload.order_id:
                raise HTTPException(422, "Select DG or AE components for one new assembly order.")
            if len(set(selected_qrs)) != len(selected_qrs) or any(not qr or len(qr) > 64 for qr in selected_qrs):
                raise HTTPException(422, "Select distinct registered Child QRs.")
            template, components = await request_components(uow.session, payload.product_code, selected_qrs)
            if len(components) != len(selected_qrs):
                raise HTTPException(422, "Selected Child QRs must belong to active packages of the chosen type.")
            common_warehouses = set.intersection(*(component["warehouse_ids"] for component in components))
            if not common_warehouses:
                raise HTTPException(409, "The selected sub-materials are no longer available together in warehouse stock.")
            warehouse_id = sorted(common_warehouses)[0]
            bom_id, bom_number, product_code, product_name = None, None, payload.product_code, template.name
            bom_items = [SimpleNamespace(material_code=item["code"], material_name=item["name"],
                                         quantity_per_unit=item["quantity"], uom=item["uom"],
                                         available_quantity=item["available_quantity"]) for item in components]
        else:
            bom = await uow.session.scalar(select(BillOfMaterialsModel).where(or_(
                BillOfMaterialsModel.product_code == payload.product_code,
                BillOfMaterialsModel.product_name == payload.product_code,
            )))
            if not bom:
                raise HTTPException(404, f"No active Bill of Materials found for product code: '{payload.product_code}'.")
            bom_id, bom_number, product_code, product_name = bom.id, bom.bom_number, bom.product_code, bom.product_name
            bom_items = (await uow.session.scalars(select(BillOfMaterialsItemModel)
                .where(BillOfMaterialsItemModel.bom_id == bom_id)
                .order_by(BillOfMaterialsItemModel.created_at))).all()
            if not bom_items:
                raise HTTPException(400, f"The active BOM '{bom_number}' has no components configured.")

        calculated_materials = []
        insufficient_materials = []
        for bi in bom_items:
            req_qty = payload.target_quantity * Decimal(str(bi.quantity_per_unit))
            avail_stock = bi.available_quantity if template_request else await uow.session.scalar(
                select(func.coalesce(func.sum(MaterialStockModel.available_quantity), Decimal("0")))
                .where(MaterialStockModel.material_code == bi.material_code)
            ) or Decimal("0")
            shortage = max(Decimal("0"), req_qty - avail_stock)
            if shortage > 0:
                insufficient_materials.append(
                    f"{bi.material_code}: requires {req_qty} {bi.uom or 'PCS'}, "
                    f"only {avail_stock} available"
                )
            calculated_materials.append({
                "material_code": bi.material_code,
                "material_name": bi.material_name,
                "quantity_per_unit": float(bi.quantity_per_unit),
                "required_quantity": float(req_qty),
                "available_quantity": float(avail_stock),
                "requested_quantity": float(req_qty),
                "received_quantity": 0.0,
                "shortage": float(shortage),
                "uom": bi.uom or "PCS",
                "status": "REQUESTED",
            })

        if insufficient_materials:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Insufficient warehouse stock. " + "; ".join(insufficient_materials),
            )

        # 4. Sequential MR Number Generation (MR-YYYY-XXXXXX)
        current_year = datetime.now().year
        mr_prefix = f"MR-{current_year}-"
        all_mr_res = await uow.session.execute(
            select(MaterialRequestModel.request_number).where(MaterialRequestModel.request_number.like(f"{mr_prefix}%"))
        )
        existing_mr_nums = all_mr_res.scalars().all()
        max_mr_seq = 0
        for mrn in existing_mr_nums:
            suffix = mrn.replace(mr_prefix, "")
            if suffix.isdigit():
                max_mr_seq = max(max_mr_seq, int(suffix))
        request_number = f"{mr_prefix}{max_mr_seq + 1:06d}"

        user_name = current_user.username if current_user and current_user.username else "Assembly Supervisor"

        # 5. Determine order number
        order = None
        if payload.order_id:
            try:
                ord_uuid = uuid.UUID(payload.order_id)
                ord_res = await uow.session.execute(
                    _scope_assembly_orders(select(AssemblyOrderModel).where(
                        or_(AssemblyOrderModel.id == ord_uuid, AssemblyOrderModel.order_number == payload.order_id)
                    ), current_user)
                )
                order = ord_res.scalars().first()
            except ValueError:
                ord_res = await uow.session.execute(_scope_assembly_orders(
                    select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == payload.order_id), current_user
                ))
                order = ord_res.scalars().first()
            _require_assembly_unit(order, current_user)
            if requested_unit and order.assembly_unit_code and order.assembly_unit_code.upper() != requested_unit:
                raise HTTPException(404, "Assembly order is outside the selected unit")
            if not unit_code and order.assembly_unit_code:
                unit_code = order.assembly_unit_code.upper()

        order_number_to_use = order.order_number if order else None
        if not order_number_to_use:
            asm_prefix = f"ASM-{current_year}-"
            all_asm_res = await uow.session.execute(
                select(AssemblyOrderModel.order_number).where(AssemblyOrderModel.order_number.like(f"{asm_prefix}%"))
            )
            existing_asm_nums = all_asm_res.scalars().all()
            max_asm_seq = 0
            for asmn in existing_asm_nums:
                suffix = asmn.replace(asm_prefix, "")
                if suffix.isdigit():
                    max_asm_seq = max(max_asm_seq, int(suffix))
            order_number_to_use = f"{asm_prefix}{max_asm_seq + 1:06d}"

        # 6. Create MaterialRequestModel first and flush so FK is satisfied
        new_mr = MaterialRequestModel(
            id=uuid.uuid4(),
            request_number=request_number,
            warehouse_id=warehouse_id,
            department="Assembly",
            assembly_unit_code=unit_code,
            requested_by=user_name,
            status="PENDING_WAREHOUSE_APPROVAL",
            priority=payload.priority.upper(),
            required_date=payload.required_date,
            remarks=f"{payload.remarks or 'Production Raw Materials'} [Assembly Order: {order_number_to_use}]",
            approval_history=[
                {
                    "status": "PENDING_WAREHOUSE_APPROVAL",
                    "actor": user_name,
                    "comments": f"Requisition created from Assembly for order {order_number_to_use} ({float(payload.target_quantity):g} {'SET' if template_request else 'PCS'} of {product_name})",
                    "timestamp": datetime.now().isoformat(),
                }
            ],
            attachments=[],
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        uow.session.add(new_mr)

        # 7. Create MaterialRequestItemModel records
        mr_items_response = []
        for itm in calculated_materials:
            m_item = MaterialRequestItemModel(
                id=uuid.uuid4(),
                request_id=new_mr.id,
                material_code=itm["material_code"],
                material_name=itm["material_name"],
                quantity=Decimal(str(itm["required_quantity"])),
                uom=itm["uom"],
            )
            uow.session.add(m_item)
            mr_items_response.append({
                "material_code": itm["material_code"],
                "material_name": itm["material_name"],
                "quantity": itm["required_quantity"],
                "available_quantity": itm["available_quantity"],
                "shortage": itm["shortage"],
                "uom": itm["uom"],
                "status": itm["status"],
            })

        # Explicitly flush MaterialRequest so it is present in PostgreSQL before AssemblyOrder FK check
        await uow.session.flush()

        # 8. Create or update Assembly Order
        if not order:
            # Load routing operations
            routing_res = await uow.session.execute(
                select(AssemblyRoutingRevisionModel).where(
                    AssemblyRoutingRevisionModel.product_code == product_code,
                    AssemblyRoutingRevisionModel.status == "ACTIVE",
                ).limit(1)
            )
            routing = routing_res.scalars().first()
            work_steps = []
            if routing and routing.operations:
                for idx, op in enumerate(sorted(routing.operations, key=lambda x: x.sequence)):
                    work_steps.append({
                        "id": str(op.id),
                        "sequence": op.sequence or ((idx + 1) * 10),
                        "name": op.operation_name,
                        "instruction": op.work_instruction or "",
                        "expected_time_minutes": op.expected_duration_minutes or 5,
                        "qc_required": bool(op.qc_required),
                        "status": "NOT_STARTED",
                        "started_at": None,
                        "completed_at": None,
                    })

            order = AssemblyOrderModel(
                id=uuid.uuid4(),
                order_number=order_number_to_use,
                material_request_id=new_mr.id,
                request_number=new_mr.request_number,
                product_code=product_code,
                product_name=product_name,
                product_id=str(bom_id) if bom_id else None,
                bom_id=bom_id,
                bom_number=bom_number,
                uom="SET" if template_request else "PCS",
                traceability_required=template_request,
                planned_quantity=payload.target_quantity,
                completed_quantity=Decimal("0"),
                rejected_quantity=Decimal("0"),
                required_date=payload.required_date,
                assigned_line=payload.assembly_line,
                priority=payload.priority.upper(),
                status="MATERIAL_PENDING",
                putaway_status="PUTAWAY_PENDING",
                department="Assembly",
                notes=payload.remarks,
                items=calculated_materials,
                assembly_steps=work_steps,
                created_by=user_name,
                assembly_unit_code=unit_code,
                created_at=datetime.now(),
                updated_at=datetime.now(),
            )
            uow.session.add(order)
        else:
            _require_assembly_unit(order, current_user)
            order.status = "MATERIAL_PENDING"
            order.material_request_id = new_mr.id
            order.request_number = new_mr.request_number
            order.items = calculated_materials
            order.updated_at = datetime.now()

        await uow.commit()

        logger.info(f"Assembly Material Request created: {request_number} linked to {order.order_number}")

        return {
            "id": str(new_mr.id),
            "request_number": new_mr.request_number,
            "order_id": str(order.id),
            "order_number": order.order_number,
            "assembly_unit_code": order.assembly_unit_code,
            "product_code": order.product_code,
            "product_name": order.product_name,
            "target_quantity": float(order.planned_quantity),
            "uom": order.uom or "PCS",
            "required_date": new_mr.required_date.isoformat(),
            "warehouse_id": new_mr.warehouse_id,
            "department": new_mr.department,
            "status": new_mr.status,
            "remarks": new_mr.remarks,
            "items_count": len(mr_items_response),
            "created_at": new_mr.created_at.isoformat(),
            "items": mr_items_response,
        }


@router.get("/material-requests")
async def list_assembly_material_requests(
    search: Optional[str] = Query(None, description="Search by request # or order #"),
    status: Optional[str] = Query(None, description="Filter by status"),
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    List all Material Requests created for Assembly.
    Reads from PostgreSQL material_request and joins with assembly_order.
    """
    async with uow:
        query = (
            select(MaterialRequestModel)
            .where(
                or_(
                    MaterialRequestModel.department.ilike("%Assembly%"),
                    MaterialRequestModel.id.in_(
                        select(AssemblyOrderModel.material_request_id).where(
                            AssemblyOrderModel.material_request_id.is_not(None)
                        )
                    ),
                )
            )
            .order_by(MaterialRequestModel.created_at.desc())
        )
        unit_code = _assembly_unit_scope(current_user)
        if unit_code is not None:
            if isinstance(unit_code, set):
                unit_codes = unit_code
                query = query.where(MaterialRequestModel.id.in_(
                    select(AssemblyOrderModel.material_request_id).where(
                        AssemblyOrderModel.assembly_unit_code.in_(unit_codes) if unit_codes else AssemblyOrderModel.id.is_(None),
                        AssemblyOrderModel.material_request_id.is_not(None),
                    )
                ))
            elif not unit_code:
                query = query.where(MaterialRequestModel.id.is_(None))
            else:
                query = query.where(MaterialRequestModel.id.in_(
                    select(AssemblyOrderModel.material_request_id).where(
                        AssemblyOrderModel.assembly_unit_code == unit_code,
                        AssemblyOrderModel.material_request_id.is_not(None),
                    )
                ))

        if status and status.upper() != "ALL":
            query = query.where(MaterialRequestModel.status.ilike(f"%{status.strip()}%"))

        res = await uow.session.execute(query)
        requests = res.scalars().all()

        results = []
        for req in requests:
            ord_res = await uow.session.execute(
                _scope_assembly_orders(select(AssemblyOrderModel).where(
                    or_(
                        AssemblyOrderModel.material_request_id == req.id,
                        AssemblyOrderModel.request_number == req.request_number,
                    )
                ).limit(1), current_user)
            )
            order = ord_res.scalars().first()

            items_res = await uow.session.execute(
                select(MaterialRequestItemModel).where(MaterialRequestItemModel.request_id == req.id)
            )
            items = _group_request_items(items_res.scalars().all())

            issue_record = await uow.session.get(MaterialIssueModel, order.material_issue_id) if order and order.material_issue_id else None
            item_list = []
            for i in items:
                available = await uow.session.scalar(
                    select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
                    .where(func.lower(InventoryLocationBalanceModel.material_code) == i.material_code.lower())
                ) or Decimal("0")
                order_item = next((oi for oi in (order.items or []) if isinstance(oi, dict) and str(oi.get("material_code", "")).lower() == i.material_code.lower()), {}) if order else {}
                received_quantity = float(order_item.get("received_quantity", 0) or 0)
                required_quantity = float(i.quantity)
                remaining_shortage = max(0.0, required_quantity - received_quantity)
                fulfillment_status = "MATERIAL_READY" if received_quantity >= required_quantity else ("SHORTAGE" if received_quantity > 0 else req.status)
                item_list.append({
                    "id": str(i.id),
                    "material_code": i.material_code,
                    "material_name": i.material_name or i.material_code,
                    "quantity": float(i.quantity),
                    "uom": i.uom,
                    "available_quantity": float(available),
                    **_material_fulfillment(i.material_code, i.quantity, order.items if order else [], issue_record.items if issue_record else []),
                    "required_quantity": required_quantity,
                    "received_quantity": received_quantity,
                    "shortage": remaining_shortage,
                    "status": fulfillment_status,
                })

            completed_pick = await uow.session.scalar(
                select(PickTaskModel.id)
                .where(
                    PickTaskModel.request_id == req.id,
                    PickTaskModel.department == "Assembly",
                    PickTaskModel.completed_at.is_not(None),
                )
                .limit(1)
            )
            effective_status = _request_display_status(req.status, order, bool(completed_pick or issue_record))
            effective_order_status = order.status if order else None

            results.append({
                "id": str(req.id),
                "request_number": req.request_number,
                "requested_by": req.requested_by,
                "assembly_unit_code": order.assembly_unit_code if order else None,
                "order_id": str(order.id) if order else None,
                "order_number": order.order_number if order else (req.remarks or "—"),
                "order_status": effective_order_status,
                "preassembly_qc_status": (await latest_status(uow.session, order.id) or ("LEGACY" if order.started_at else "PENDING")) if order else "PENDING",
                "issue_transaction_exists": bool(order and order.material_issue_id) or bool(completed_pick),
                "material_issue_id": str(order.material_issue_id) if order and order.material_issue_id else None,
                "issue_transaction": {
                    "issue_number": issue_record.issue_number,
                    "issued_at": issue_record.issued_at.isoformat() if issue_record.issued_at else None,
                    "issued_by": issue_record.issued_by,
                    "items": issue_record.items or [],
                } if issue_record else None,
                "product_code": order.product_code if order else "",
                "product_name": order.product_name if order else "Manufactured Goods",
                "target_quantity": float(order.planned_quantity) if order else sum(float(i.quantity) for i in items),
                "uom": order.uom if order else "PCS",
                "items_count": len(items),
                "warehouse_id": req.warehouse_id,
                # ISSUED is valid only when the persisted issue transaction is linked.
                # Legacy requests without that transaction remain pending.
                "status": effective_status,
                "priority": req.priority or "NORMAL",
                "required_date": req.required_date.isoformat() if req.required_date else None,
                "remarks": req.remarks,
                "created_at": req.created_at.isoformat() if req.created_at else None,
                "material_received_by": getattr(order, "material_received_by", None),
                "material_received_at": order.material_received_at.isoformat() if getattr(order, "material_received_at", None) else None,
                "items": item_list,
            })

        if search:
            sterm = search.strip().lower()
            results = [
                r for r in results
                if sterm in r["request_number"].lower()
                or (r["order_number"] and sterm in r["order_number"].lower())
                or (r["product_name"] and sterm in r["product_name"].lower())
            ]

        return results


@router.get("/material-requests/picking-tasks")
async def list_assembly_picking_tasks(
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    async with uow:
        tasks = (await uow.session.execute(
            select(PickTaskModel)
            .where(PickTaskModel.department == "Assembly")
            .order_by(PickTaskModel.created_at.desc())
        )).scalars().all()
        output = []
        for task in tasks:
            request = await uow.session.get(MaterialRequestModel, task.request_id) if task.request_id else None
            assembly_unit_code = request.assembly_unit_code if request else None
            if not assembly_unit_code and task.request_id:
                assembly_unit_code = await uow.session.scalar(
                    select(AssemblyOrderModel.assembly_unit_code)
                    .where(AssemblyOrderModel.material_request_id == task.request_id)
                    .where(AssemblyOrderModel.assembly_unit_code.is_not(None))
                    .limit(1)
                )
            task_scope = _assembly_unit_scope(current_user)
            if isinstance(task_scope, set) and (assembly_unit_code or "").upper() not in task_scope:
                continue
            if isinstance(task_scope, str) and (not task_scope or (assembly_unit_code or "").upper() != task_scope):
                continue
            task_items = task.items or []
            first_item = task_items[0] if task_items else {}
            enriched_items = []
            for item in task_items:
                requested_quantity = Decimal(str(item.get("requested_quantity") or item.get("quantity") or 0))
                picked_quantity = Decimal(str(item.get("picked_quantity") or item.get("issued_quantity") or 0))
                item_completed = requested_quantity > 0 and picked_quantity >= requested_quantity
                pick_movements = (await uow.session.scalars(
                    select(InventoryMovementHistoryModel)
                    .where(InventoryMovementHistoryModel.reference_document == task.task_number)
                    .where(InventoryMovementHistoryModel.movement_type == "TAKEAWAY")
                    .where(func.lower(InventoryMovementHistoryModel.material_code) == str(item.get("material_code", "")).lower())
                    .order_by(InventoryMovementHistoryModel.performed_at, InventoryMovementHistoryModel.id)
                )).all()
                picked_by_location = {}
                for movement in pick_movements:
                    code = str(movement.from_location or "").strip()
                    if code:
                        picked_by_location[code] = picked_by_location.get(code, Decimal("0")) + movement.quantity
                pick_locations = [
                    {"location_code": code, "picked_quantity": float(quantity)}
                    for code, quantity in picked_by_location.items()
                ]
                location = await uow.session.scalar(
                    select(StorageLocationModel.location_code)
                    .join(InventoryLocationBalanceModel, InventoryLocationBalanceModel.storage_location_id == StorageLocationModel.id)
                    .where(InventoryLocationBalanceModel.warehouse_id == task.warehouse_id)
                    .where(func.lower(InventoryLocationBalanceModel.material_code) == str(item.get("material_code", "")).lower())
                    .where(InventoryLocationBalanceModel.available_quantity > 0)
                    .order_by(InventoryLocationBalanceModel.available_quantity.desc())
                    .limit(1)
                )
                if not location:
                    location = await uow.session.scalar(
                        select(StorageLocationModel.location_code)
                        .join(InventoryLocationBalanceModel, InventoryLocationBalanceModel.storage_location_id == StorageLocationModel.id)
                        .where(func.lower(InventoryLocationBalanceModel.material_code) == str(item.get("material_code", "")).lower())
                        .where(InventoryLocationBalanceModel.available_quantity > 0)
                        .order_by(InventoryLocationBalanceModel.available_quantity.desc())
                        .limit(1)
                    )
                # Match the FIFO batch enforced at confirmation, rather than
                # offering a generic material QR that cannot pass validation.
                batch_number = None
                if not task.completed_at and location:
                    warehouse = await uow.session.scalar(
                        select(InventoryLocationBalanceModel.warehouse_id)
                        .join(StorageLocationModel, StorageLocationModel.id == InventoryLocationBalanceModel.storage_location_id)
                        .where(StorageLocationModel.location_code == location)
                        .where(func.lower(InventoryLocationBalanceModel.material_code) == str(item.get("material_code", "")).lower())
                        .limit(1)
                    )
                    movements = (await uow.session.scalars(
                        select(InventoryMovementHistoryModel)
                        .where(InventoryMovementHistoryModel.warehouse_id == warehouse)
                        .where(func.lower(InventoryMovementHistoryModel.material_code) == str(item.get("material_code", "")).lower())
                        .where(InventoryMovementHistoryModel.batch_lot.is_not(None))
                        .order_by(InventoryMovementHistoryModel.performed_at, InventoryMovementHistoryModel.id)
                    )).all()
                    balances = {}
                    first_seen = {}
                    for movement in movements:
                        lot = (movement.batch_lot or "").strip()
                        kind = movement.movement_type.upper()
                        if lot and kind in ("PUTAWAY", "RETURN"):
                            balances[lot] = balances.get(lot, Decimal("0")) + movement.quantity
                            first_seen.setdefault(lot, movement.performed_at.replace(tzinfo=None))
                        elif lot and kind in ("TAKEAWAY", "DISPATCH"):
                            balances[lot] = max(Decimal("0"), balances.get(lot, Decimal("0")) - movement.quantity)
                    candidates = [lot for lot in balances if balances[lot] > 0]
                    if candidates:
                        batch_number = min(candidates, key=lambda lot: (first_seen[lot], lot.casefold()))
                enriched_items.append({
                    **item,
                    "pick_location": location or item.get("pick_location"),
                    "pick_locations": pick_locations,
                    "status": "COMPLETED" if item_completed else ("IN_PROGRESS" if picked_quantity > 0 else "PENDING"),
                    "confirmation": {
                        "confirmed": item_completed,
                        "confirmed_by": item.get("picked_by") if item_completed else None,
                        "confirmed_at": item.get("picked_at") if item_completed else None,
                        "material_qr": item.get("material_scan"),
                        "rack_qr": item.get("zone_scan"),
                        "batch_number": item.get("batch_number") or item.get("batch_lot_number"),
                    },
                    **({"batch_number": batch_number, "material_qr": f"QR-BATCH-{batch_number}"} if batch_number else {}),
                })
            issue_record = await uow.session.scalar(
                select(MaterialIssueModel).where(MaterialIssueModel.request_id == task.request_id).order_by(MaterialIssueModel.issued_at.desc()).limit(1)
            ) if task.request_id else None
            output.append({
                "id": str(task.id), "task_number": task.task_number, "request_number": task.request_number,
                "assembly_unit_code": assembly_unit_code,
                "requested_from": assembly_unit_code,
                "status": task.status if task.completed_at else ("PENDING" if task.status == "COMPLETED" else task.status),
                "destination": assembly_unit_code or task.destination,
                "destination_label": f"Assembly Unit {assembly_unit_code}" if assembly_unit_code else task.destination,
                "items": enriched_items,
                "warehouse_id": task.warehouse_id, "assigned_to": task.assigned_to,
                "confirmation": {"confirmed": bool(task.completed_at or issue_record),
                                 "confirmed_by": (issue_record.issued_by if issue_record else task.completed_by),
                                 "confirmed_at": ((issue_record.issued_at if issue_record else task.completed_at).isoformat()
                                                  if (issue_record or task.completed_at) else None),
                                 "material_qr": ((issue_record.items or [{}])[0].get("material_scan") if issue_record else None) or first_item.get("material_scan"),
                                 "rack_qr": ((issue_record.items or [{}])[0].get("zone_scan") if issue_record else None) or first_item.get("zone_scan"),
                                 "batch_number": ((issue_record.items or [{}])[0].get("batch_number") if issue_record else None) or first_item.get("batch_number") or first_item.get("batch_lot_number")},
            })
        return output


class AssemblyPickConfirmationPayload(BaseModel):
    material_scan: str = Field(..., min_length=1)
    zone_scan: str = Field(..., min_length=1)
    quantity: Decimal = Field(..., gt=0)


@router.post("/material-requests/picking-tasks/{task_id}/complete")
async def complete_assembly_picking_task(
    task_id: str,
    payload: AssemblyPickConfirmationPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """Record physical confirmation for an Assembly PickTaskModel."""
    async with uow:
        try:
            task_uuid = uuid.UUID(task_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Assembly picking task ID.")
        task = await uow.session.get(PickTaskModel, task_uuid, with_for_update=True)
        if not task or task.department != "Assembly":
            raise HTTPException(status_code=404, detail="Assembly picking task not found.")
        if task.completed_at or task.status == "COMPLETED":
            raise HTTPException(status_code=409, detail="Assembly picking task is already completed.")
        items = list(task.items or [])
        if not items:
            raise HTTPException(status_code=422, detail="Assembly picking task has no materials to pick.")
        material_scan = payload.material_scan
        # Completed-GRN QR labels contain a human-readable multi-line payload
        # ("Material Code: ..."), while older labels use QR-/JSON formats.
        # Normalize that payload before matching the task item.
        material_scan_upper = material_scan.upper()
        material_payload_fields: dict[str, str] = {}
        for line in material_scan.splitlines():
            key, separator, value = line.partition(":")
            if separator:
                material_payload_fields[key.strip().lower().replace(" ", "_")] = value.strip()
        scanned_material_code = (
            material_payload_fields.get("material_code")
            or material_payload_fields.get("item_code")
            or ""
        ).strip()
        if scanned_material_code:
            material_scan_upper = scanned_material_code.upper()
        scanned_batch_number = (
            material_payload_fields.get("batch_number")
            or material_payload_fields.get("batch_lot")
            or material_payload_fields.get("batch")
            or ""
        ).strip()
        if not scanned_batch_number:
            batch_match = re.search(r"(?:QR-)?BATCH[-:]([A-Z0-9._/-]+)", material_scan, re.IGNORECASE)
            if batch_match:
                scanned_batch_number = batch_match.group(1).strip()
        registered_scan = await find_registered_material_qr(uow.session, material_scan)
        child_locations = []
        if registered_scan and registered_scan.kind == "PARENT":
            material_scan_upper = registered_scan.master_code.upper()
        elif registered_scan and registered_scan.kind == "CHILD":
            child_locations = (await uow.session.execute(select(
                PutawayMovementModel.material_code, PutawayMovementModel.batch_lot,
                PutawayMovementModel.destination_location,
            ).where(PutawayMovementModel.material_package_qr_id == registered_scan.id))).all()
        matched_items = [
            item for item in items
            if str(item.get("material_code") or "").upper() in material_scan_upper
        ]
        if child_locations:
            child_codes = {row.material_code.upper() for row in child_locations if row.batch_lot}
            matched_items = [item for item in items if str(item.get("material_code") or "").upper() in child_codes]
            if len(matched_items) != 1:
                raise HTTPException(422, "The Child QR does not identify a single material on this pick.")
        if not matched_items and scanned_batch_number and len(items) == 1:
            matched_items = items
        if not matched_items:
            raise HTTPException(status_code=422, detail="Material QR does not match this Assembly picking task.")
        if registered_scan and registered_scan.kind == "PARENT":
            matched_items = [item for item in matched_items if
                             str(item.get("material_code") or "").upper() == registered_scan.master_code.upper()]
            if not matched_items:
                raise HTTPException(422, "The scanned package is not required by this pick.")
        matched_item = matched_items[0]
        material_code = str(matched_item.get("material_code") or "").strip()
        material_identity = await find_registered_material_qr(uow.session, material_code)
        if material_identity and material_identity.kind == "CHILD" and (
            not registered_scan or registered_scan.id != material_identity.id
        ):
            raise HTTPException(422, "Scan the original Child QR for this sub-material.")
        package_id = await registered_package_for_code(uow.session, material_code)
        if package_id and (not registered_scan or registered_scan.kind != "PARENT"
                           or registered_scan.material_id != package_id or payload.quantity != 1):
            raise HTTPException(422, "Scan the original Parent QR and pick one physical package at a time.")
        if registered_scan and registered_scan.kind == "CHILD" and not child_locations:
            # Component stock must be linked to the exact GRN batch, not just a display code.
            child_batch = await uow.session.scalar(
                select(GrnBatchModel.batch_number).join(GrnBatchQrModel, GrnBatchQrModel.batch_id == GrnBatchModel.id)
                .join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
                .where(GrnBatchQrModel.qr_code == material_scan,
                       func.upper(GrnBatchQrModel.item_code) == material_code.upper(),
                       GrnLineModel.material_package_id == registered_scan.material_id,
                       GrnBatchModel.superseded.is_(False)).limit(1)
            )
            if not child_batch:
                raise HTTPException(422, "This Child QR is not linked to an issued stock batch.")
            scanned_batch_number = child_batch
        requested = Decimal(str(matched_item.get("requested_quantity") or matched_item.get("quantity") or 0))
        already_picked = Decimal(str(matched_item.get("picked_quantity") or matched_item.get("issued_quantity") or 0))
        remaining_to_pick = max(Decimal("0"), requested - already_picked)
        if remaining_to_pick <= 0:
            raise HTTPException(status_code=409, detail=f"Pickup for {material_code} is already completed.")
        if payload.quantity > remaining_to_pick:
            raise HTTPException(
                status_code=422,
                detail=f"Picked quantity cannot exceed remaining quantity for {material_code} ({remaining_to_pick}).",
            )
        now = datetime.utcnow()

        # Completing the physical warehouse pick is the inventory issue event.
        # Lock and decrement both the rack balance and aggregate material stock
        # in the same transaction so the Inventory screen reflects the pickup.
        # The scanned bin is authoritative. Older tasks may carry a generic
        # warehouse id (for example WH-01) while the persisted rack balance
        # belongs to the warehouse shown in the Inventory screen.
        zone_scan = payload.zone_scan.strip()
        location_filters = [
            func.lower(InventoryLocationBalanceModel.material_code) == material_code.lower(),
        ]
        if child_locations:
            issued_lots = [row for row in child_locations if row.batch_lot and row.material_code.upper() == material_code.upper()]
            if material_identity and material_identity.kind == "CHILD":
                # A rack transfer preserves the lot and changes the physical bin.
                location_filters.append(InventoryLocationBalanceModel.batch_number.in_([row.batch_lot for row in issued_lots]))
            else:
                location_filters.append(or_(*[
                    and_(InventoryLocationBalanceModel.batch_number == row.batch_lot,
                         StorageLocationModel.location_code == row.destination_location)
                    for row in issued_lots
                ]))
        if zone_scan:
            # BIN QR values are normally the persisted location code. Accept
            # common prefixed forms as well, but never treat a material QR as
            # a location scan.
            if "MATERIAL CODE:" in zone_scan.upper() or "MATERIAL NAME:" in zone_scan.upper():
                raise HTTPException(status_code=422, detail="Scan the BIN/location QR in the second field, not the material QR.")
            location_filters.append(
                or_(
                    func.upper(StorageLocationModel.location_code) == zone_scan.upper(),
                    func.upper(StorageLocationModel.location_code) == f"LOC-{zone_scan.upper()}",
                    StorageLocationModel.bin_id.in_(
                        select(WarehouseBinModel.id).where(
                            func.upper(WarehouseBinModel.qr_identifier) == zone_scan.upper()
                        )
                    ),
                )
            )
        else:
            location_filters.append(InventoryLocationBalanceModel.warehouse_id == (task.warehouse_id or "WH-01"))
        # A material may have several batches at the same BIN. When the
        # scanned material label identifies a batch, reserve and decrement
        # that batch's location balance instead of whichever lot happens to
        # have the largest available quantity.
        if scanned_batch_number:
            location_filters.append(
                func.upper(InventoryLocationBalanceModel.batch_number)
                == scanned_batch_number.upper()
            )
        location_res = await uow.session.execute(
            select(InventoryLocationBalanceModel, StorageLocationModel)
            .join(StorageLocationModel, StorageLocationModel.id == InventoryLocationBalanceModel.storage_location_id)
            .where(*location_filters)
            .order_by(InventoryLocationBalanceModel.available_quantity.desc())
            .with_for_update()
        )
        location_pair = location_res.first()
        if not location_pair:
            raise HTTPException(status_code=422, detail=f"Scanned BIN does not contain available inventory for {material_code}.")
        location_balance, picked_location = location_pair
        if child_locations:
            scanned_batch_number = location_balance.batch_number
        if package_id:
            package_lot = location_balance.batch_number
            matching_batch = await uow.session.scalar(
                select(GrnBatchModel.id).join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
                .where(GrnBatchModel.batch_number == package_lot,
                       GrnLineModel.material_package_id == package_id,
                       GrnBatchModel.superseded.is_(False)).limit(1)
            ) if package_lot else None
            if not matching_batch:
                raise HTTPException(409, "The bin stock is not traceable to this registered package's receipt.")
            scanned_batch_number = package_lot
        if location_balance.available_quantity < payload.quantity:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Only {location_balance.available_quantity} {location_balance.uom} of {material_code} "
                    f"is available in scanned BIN {picked_location.location_code}. "
                    "Confirm that quantity, then scan the next BIN for the remainder."
                ),
            )

        # Enforce FIFO against the net batch movement ledger. Sum signed
        # movements instead of clamping after each event: legacy records can
        # have timezone-normalized timestamps that place a TAKEAWAY before its
        # PUTAWAY, and chronological replay would incorrectly restore stock.
        movement_res = await uow.session.execute(
            select(InventoryMovementHistoryModel)
            .where(
                func.lower(InventoryMovementHistoryModel.material_code) == material_code.lower(),
                InventoryMovementHistoryModel.warehouse_id == location_balance.warehouse_id,
                InventoryMovementHistoryModel.batch_lot.is_not(None),
            )
            .order_by(InventoryMovementHistoryModel.performed_at, InventoryMovementHistoryModel.id)
        )
        batch_balances: dict[str, Decimal] = {}
        batch_first_seen: dict[str, datetime] = {}
        for movement in movement_res.scalars().all():
            lot = (movement.batch_lot or "").strip()
            if not lot:
                continue
            movement_kind = movement.movement_type.upper()
            if movement_kind in ("PUTAWAY", "RETURN"):
                batch_balances[lot] = batch_balances.get(lot, Decimal("0")) + movement.quantity
                batch_first_seen.setdefault(lot, movement.performed_at.replace(tzinfo=None))
            elif movement_kind in ("TAKEAWAY", "DISPATCH"):
                batch_balances[lot] = batch_balances.get(lot, Decimal("0")) - movement.quantity
        eligible_batches = [
            (lot, max(Decimal("0"), quantity), batch_first_seen.get(lot, now))
            for lot, quantity in batch_balances.items()
            if quantity > 0
        ]
        eligible_batches.sort(key=lambda row: (row[2], row[0].casefold()))
        # Location balances remain authoritative if old picks predate batch
        # movement history; cap reconstructed lots to physically available stock.
        available_total_res = await uow.session.execute(
            select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
            .where(
                func.lower(InventoryLocationBalanceModel.material_code) == material_code.lower(),
                InventoryLocationBalanceModel.warehouse_id == location_balance.warehouse_id,
            )
        )
        remaining_total = Decimal(str(available_total_res.scalar() or 0))
        capped_batches = []
        for lot, quantity, first_seen in eligible_batches:
            capped_quantity = min(quantity, remaining_total)
            if capped_quantity > 0:
                capped_batches.append((lot, capped_quantity, first_seen))
                remaining_total -= capped_quantity
        if capped_batches:
            oldest_batch, oldest_quantity, _ = capped_batches[0]
            if not scanned_batch_number:
                raise HTTPException(
                    status_code=409,
                    detail=f"FIFO: Scan the batch label. Pick the oldest available batch {oldest_batch} first.",
                )
            selected_batch = next(
                (row for row in capped_batches if row[0].casefold() == scanned_batch_number.casefold()),
                None,
            )
            if selected_batch is None:
                raise HTTPException(status_code=409, detail=f"FIFO: Batch {scanned_batch_number} has no eligible stock available.")
            if selected_batch[0] != oldest_batch:
                raise HTTPException(
                    status_code=409,
                    detail=f"FIFO: Older batch {oldest_batch} ({oldest_quantity} available) is still in stock. Clear it before picking batch {selected_batch[0]}.",
                )
            if payload.quantity > oldest_quantity:
                raise HTTPException(
                    status_code=409,
                    detail=f"FIFO: Only {oldest_quantity} remains in oldest batch {oldest_batch}. Pick it before moving to a newer batch.",
                )
        stock_res = await uow.session.execute(
            select(MaterialStockModel)
            .where(func.lower(MaterialStockModel.material_code) == material_code.lower())
            .with_for_update()
        )
        stock = stock_res.scalars().first()
        # Location balances are authoritative after putaway. Older putaway
        # records may have the correct quantity in the BIN but a stale zero in
        # the aggregate material stock row, so reconcile it before picking.
        location_available = location_balance.available_quantity
        if stock and stock.available_quantity < location_available:
            stock.available_quantity = location_available
        if stock and stock.on_hand_quantity < location_available:
            stock.on_hand_quantity = location_available
        if not stock or stock.available_quantity < payload.quantity or stock.on_hand_quantity < payload.quantity:
            available = stock.available_quantity if stock else location_available
            raise HTTPException(status_code=409, detail=f"Insufficient aggregate inventory for {material_code}: {available} available.")
        location_balance.available_quantity -= payload.quantity
        location_balance.quantity = max(Decimal("0"), location_balance.quantity - payload.quantity)
        location_balance.updated_at = now
        picked_location.occupied_quantity = max(
            Decimal("0"),
            (picked_location.occupied_quantity or Decimal("0")) - payload.quantity,
        )
        if picked_location.bin_id:
            picked_bin = await uow.session.get(
                WarehouseBinModel, picked_location.bin_id, with_for_update=True
            )
            if picked_bin:
                picked_bin.occupied_quantity = max(
                    Decimal("0"),
                    (picked_bin.occupied_quantity or Decimal("0")) - payload.quantity,
                )
                picked_bin.updated_at = now
        stock.available_quantity -= payload.quantity
        stock.on_hand_quantity -= payload.quantity
        stock.updated_at = now

        updated_items = []
        for item in items:
            item_copy = dict(item)
            if str(item_copy.get("material_code") or "").strip().casefold() == material_code.casefold():
                new_picked_quantity = already_picked + payload.quantity
                previous_scans = list(item_copy.get("qc_pick_scans") or [])
                if already_picked and not previous_scans:
                    previous_scans.append({"quantity": str(already_picked), "qr": item_copy.get("material_scan")})
                previous_scans.append({"quantity": str(payload.quantity), "qr": material_scan})
                item_copy.update(
                    qc_pick_scans=previous_scans,
                    picked_quantity=float(new_picked_quantity),
                    material_scan=material_scan,
                    zone_scan=payload.zone_scan.strip(),
                    batch_number=scanned_batch_number or (capped_batches[0][0] if capped_batches else None),
                    picked_by=current_user.username if current_user and current_user.username else "Warehouse Operator",
                    picked_at=now.isoformat() if new_picked_quantity >= requested else None,
                )
            updated_items.append(item_copy)
        picked_batch = scanned_batch_number or (capped_batches[0][0] if capped_batches else None)
        if picked_batch:
            uow.session.add(InventoryMovementHistoryModel(
                movement_type="TAKEAWAY",
                material_code=material_code,
                material_name=location_balance.material_name,
                material_qr=material_scan[:128],
                grn_number=location_balance.last_grn_number,
                batch_lot=picked_batch,
                from_location=picked_location.location_code,
                to_location="ASSEMBLY",
                from_bin_id=picked_location.bin_id,
                to_bin_id=None,
                quantity=payload.quantity,
                uom=location_balance.uom,
                stock_before=location_balance.available_quantity + payload.quantity,
                stock_after=location_balance.available_quantity,
                performed_by=current_user.username if current_user and current_user.username else "Warehouse Operator",
                warehouse_id=location_balance.warehouse_id,
                warehouse_ref_id=picked_location.warehouse_ref_id,
                reference_document=task.task_number,
                remarks="FIFO-checked Assembly pick",
                performed_at=now,
            ))
        # PickTaskModel.completed_at is stored as TIMESTAMP WITHOUT TIME ZONE.
        # Use a naive UTC application timestamp to match the existing schema.
        task.items = updated_items
        all_items_picked = all(
            Decimal(str(item.get("picked_quantity") or item.get("issued_quantity") or 0))
            >= Decimal(str(item.get("requested_quantity") or item.get("quantity") or 0))
            for item in updated_items
            if Decimal(str(item.get("requested_quantity") or item.get("quantity") or 0)) > 0
        )
        task.status = "COMPLETED" if all_items_picked else "IN_PROGRESS"
        task.completed_at = now if all_items_picked else None
        task.completed_by = (
            current_user.username if current_user and current_user.username else "Warehouse Operator"
        ) if all_items_picked else None
        # A completed physical pick is the warehouse issue event for an
        # Assembly request. Keep the request/order dashboards in sync.
        if task.request_id and all_items_picked:
            req = await uow.session.get(MaterialRequestModel, task.request_id, with_for_update=True)
            if req and req.status not in ("ISSUED", "RECEIVED"):
                req.status = "ISSUED"
                history = list(req.approval_history or [])
                history.append({
                    "status": "ISSUED",
                    "actor": task.completed_by,
                    "comments": f"Warehouse picking confirmed under {task.task_number}.",
                    "timestamp": now.isoformat(),
                })
                req.approval_history = history
            order = (await uow.session.execute(
                _scope_assembly_orders(select(AssemblyOrderModel).where(
                    or_(AssemblyOrderModel.material_request_id == task.request_id,
                        AssemblyOrderModel.request_number == task.request_number)
                ).limit(1), current_user)
            )).scalars().first()
            if order:
                if not order.material_issue_id:
                    issue_items = [
                        {
                            **item,
                            "issued_quantity": item.get("picked_quantity", item.get("requested_quantity", 0)),
                            "status": "ISSUED",
                        }
                        for item in updated_items
                    ]
                    material_issue = MaterialIssueModel(
                        id=uuid.uuid4(),
                        issue_number=f"ISS-{now.year}-{uuid.uuid4().hex[:6].upper()}",
                        pick_task_id=task.id,
                        request_id=task.request_id,
                        department="Assembly",
                        items=issue_items,
                        issued_by=task.completed_by,
                        received_by="PENDING RECEIPT",
                        issued_at=now,
                    )
                    uow.session.add(material_issue)
                    await uow.session.flush()
                    order.material_issue_id = material_issue.id
                order.pick_task_id = task.id
                order.status = "MATERIAL_ISSUED"
        await uow.commit()
        return {
            "id": str(task.id),
            "task_number": task.task_number,
            "status": task.status,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        }


@router.get("/material-requests/{request_id}")
async def get_assembly_material_request_detail(
    request_id: str,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Get detailed information for a specific Assembly Material Request.
    """
    async with uow:
        try:
            req_uuid = uuid.UUID(request_id)
            q = select(MaterialRequestModel).where(
                or_(MaterialRequestModel.id == req_uuid, MaterialRequestModel.request_number == request_id)
            )
        except ValueError:
            q = select(MaterialRequestModel).where(MaterialRequestModel.request_number == request_id)

        res = await uow.session.execute(q)
        req = res.scalars().first()
        if not req:
            raise HTTPException(status_code=404, detail=f"Material request '{request_id}' not found.")

        ord_res = await uow.session.execute(
            _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.material_request_id == req.id, AssemblyOrderModel.request_number == req.request_number)
            ).limit(1), current_user)
        )
        order = ord_res.scalars().first()
        _require_assembly_unit(order, current_user)

        items_res = await uow.session.execute(
            select(MaterialRequestItemModel).where(MaterialRequestItemModel.request_id == req.id)
        )
        items = _group_request_items(items_res.scalars().all())

        material_issue_data = None
        if order and order.material_issue_id:
            iss_res = await uow.session.execute(
                select(MaterialIssueModel).where(MaterialIssueModel.id == order.material_issue_id)
            )
            issue_rec = iss_res.scalars().first()
            if issue_rec:
                material_issue_data = {
                    "id": str(issue_rec.id),
                    "issue_number": issue_rec.issue_number,
                    "issued_by": issue_rec.issued_by,
                    "received_by": issue_rec.received_by,
                    "issued_at": issue_rec.issued_at.isoformat(),
                    "items": issue_rec.items,
                }

        completed_pick = await uow.session.scalar(select(PickTaskModel.id).where(
            PickTaskModel.request_id == req.id, PickTaskModel.department == "Assembly",
            PickTaskModel.completed_at.is_not(None),
        ).limit(1))
        return {
            "id": str(req.id),
            "request_number": req.request_number,
            "assembly_unit_code": order.assembly_unit_code if order else None,
            "order_id": str(order.id) if order else None,
            "order_number": order.order_number if order else None,
            "order_status": order.status if order else req.status,
            "product_code": order.product_code if order else "",
            "product_name": order.product_name if order else "",
            "target_quantity": float(order.planned_quantity) if order else 0,
            "uom": order.uom if order else "PCS",
            "items_count": len(items),
            "warehouse_id": req.warehouse_id,
            "status": _request_display_status(req.status, order, bool(completed_pick or material_issue_data)),
            "priority": req.priority or "NORMAL",
            "required_date": req.required_date.isoformat() if req.required_date else None,
            "remarks": req.remarks,
            "material_received_by": getattr(order, "material_received_by", None),
            "material_received_at": order.material_received_at.isoformat() if getattr(order, "material_received_at", None) else None,
            "material_issue": material_issue_data,
            "created_at": req.created_at.isoformat() if req.created_at else None,
            "items": [
                {
                    **_material_fulfillment(i.material_code, i.quantity, order.items if order else [], (material_issue_data or {}).get("items", [])),
                    "id": str(i.id),
                    "material_code": i.material_code,
                    "material_name": i.material_name or i.material_code,
                    "quantity": float(i.quantity),
                    "uom": i.uom,
                }
                for i in items
            ],
            "approval_history": req.approval_history or [],
        }


# ==============================================================================
# STEP 2: WAREHOUSE ISSUE & ASSEMBLY MATERIAL RECEIPT
# ==============================================================================
class WarehouseIssueRequestPayload(BaseModel):
    warehouse_id: Optional[str] = "WH-01"
    remarks: Optional[str] = None


class ApproveAssemblyMaterialRequestPayload(BaseModel):
    approved_items: Optional[List[dict]] = None
    remarks: Optional[str] = None


class RejectAssemblyMaterialRequestPayload(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


@router.post("/material-requests/{request_id}/approve")
async def approve_assembly_material_request(
    request_id: str,
    payload: ApproveAssemblyMaterialRequestPayload | None = None,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """Approve and reserve an Assembly request; physical issue remains a later step."""
    async with uow:
        try:
            request_uuid = uuid.UUID(request_id)
            query = select(MaterialRequestModel).where(MaterialRequestModel.id == request_uuid)
        except ValueError:
            query = select(MaterialRequestModel).where(MaterialRequestModel.request_number == request_id)
        req = (await uow.session.execute(query)).scalars().first()
        if not req:
            raise HTTPException(status_code=404, detail=f"Material request '{request_id}' not found.")
        # Resolve the linked assembly order before creating the picking task.
        # The approval path uses its pick_task_id to remain idempotent; leaving
        # this lookup out caused a NameError and returned a 500 response.
        order_res = await uow.session.execute(
            _scope_assembly_orders(select(AssemblyOrderModel)
            .where(
                or_(
                    AssemblyOrderModel.material_request_id == req.id,
                    AssemblyOrderModel.request_number == req.request_number,
                )
            )
            .limit(1), current_user)
        )
        order = order_res.scalars().first()
        if not order:
            raise HTTPException(
                status_code=404,
                detail=f"No linked Assembly Order found for request '{req.request_number}'.",
            )
        if req.status in ("ISSUED", "RECEIVED"):
            raise HTTPException(status_code=409, detail="Issued material requests cannot be approved again.")
        items = (await uow.session.execute(select(MaterialRequestItemModel).where(MaterialRequestItemModel.request_id == req.id))).scalars().all()
        approved_by_code = {
            str(item.get("material_code")): Decimal(str(item.get("approved_quantity", 0)))
            for item in (payload.approved_items if payload and payload.approved_items else [])
            if item.get("material_code")
        }
        shortages = []
        approved_total = 0
        for item in items:
            available = await uow.session.scalar(
                select(func.coalesce(func.sum(InventoryLocationBalanceModel.available_quantity), Decimal("0")))
                .where(func.lower(InventoryLocationBalanceModel.material_code) == item.material_code.lower())
            ) or Decimal("0")
            approved_qty = approved_by_code.get(item.material_code, item.quantity)
            if approved_qty < 0 or approved_qty > item.quantity:
                raise HTTPException(status_code=422, detail=f"Approved quantity for {item.material_code} must be between 0 and {item.quantity}")
            if approved_qty > available:
                approved_qty = available
            item.approved_quantity = approved_qty
            approved_total += 1 if approved_qty > 0 else 0
            if approved_qty < item.quantity:
                shortages.append(f"{item.material_code}: {available} available, {item.quantity} required")
        if not approved_total:
            raise HTTPException(status_code=409, detail="No stock was approved for this request")
        if shortages:
            raise HTTPException(status_code=409, detail="Insufficient available stock: " + "; ".join(shortages))
        now = datetime.now()
        actor = current_user.username if current_user and current_user.username else "Warehouse Manager"
        req.status = "PARTIALLY_APPROVED" if shortages else "APPROVED"
        req.approved_by = actor
        req.approved_at = now
        history = list(req.approval_history or [])
        history.append({"status": req.status, "actor": actor, "comments": payload.remarks if payload and payload.remarks else "Stock availability verified; request released for picking.", "timestamp": now.isoformat()})
        req.approval_history = history
        if order and not order.pick_task_id:
            task_prefix = f"PT-{datetime.now().year}-"
            existing_tasks = (await uow.session.execute(select(PickTaskModel.task_number).where(PickTaskModel.task_number.like(f"{task_prefix}%")))).scalars().all()
            seq = max([int(value.replace(task_prefix, "")) for value in existing_tasks if value.replace(task_prefix, "").isdigit()] or [0]) + 1
            location = await uow.session.scalar(
                select(StorageLocationModel.location_code)
                .join(InventoryLocationBalanceModel, InventoryLocationBalanceModel.storage_location_id == StorageLocationModel.id)
                .where(InventoryLocationBalanceModel.warehouse_id == req.warehouse_id)
                .where(func.lower(InventoryLocationBalanceModel.material_code) == items[0].material_code.lower())
                .where(InventoryLocationBalanceModel.available_quantity > 0)
                .order_by(InventoryLocationBalanceModel.available_quantity.desc())
                .limit(1)
            ) if items else None
            pick_task = PickTaskModel(
                id=uuid.uuid4(), task_number=f"{task_prefix}{seq:06d}", request_id=req.id,
                request_number=req.request_number, warehouse_id=req.warehouse_id, department="Assembly",
                items=[{"material_code": item.material_code, "material_name": item.material_name or item.material_code,
                        "requested_quantity": float(item.approved_quantity), "picked_quantity": 0, "uom": item.uom}
                       for item in items if item.approved_quantity > 0],
                status="PENDING", destination=location or "Warehouse inventory location",
                created_by=actor, created_at=now,
            )
            uow.session.add(pick_task)
            await uow.session.flush()
            order.pick_task_id = pick_task.id
            order.status = "MATERIAL_PICKING"
        uow.session.add(NotificationModel(user_role="ASSEMBLY_OPERATOR", title=f"Material request {req.status}: {req.request_number}", message=f"Warehouse approved material quantities for {req.request_number}; picking task is ready.", link=f"/assembly/material-requests?request={req.id}"))
        await uow.commit()
        return {"id": str(req.id), "request_number": req.request_number, "status": req.status}


@router.post("/material-requests/{request_id}/reject")
async def reject_assembly_material_request(
    request_id: str,
    payload: RejectAssemblyMaterialRequestPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    async with uow:
        try:
            query = select(MaterialRequestModel).where(MaterialRequestModel.id == uuid.UUID(request_id))
        except ValueError:
            query = select(MaterialRequestModel).where(MaterialRequestModel.request_number == request_id)
        req = (await uow.session.execute(query.with_for_update())).scalars().first()
        if not req:
            raise HTTPException(status_code=404, detail="Material request not found")
        if req.status in {"ISSUED", "RECEIVED", "REJECTED"}:
            raise HTTPException(status_code=409, detail="Material request cannot be rejected in its current status")
        actor = current_user.username if current_user and current_user.username else "Warehouse Manager"
        req.status = "REJECTED"
        history = list(req.approval_history or [])
        history.append({"status": "REJECTED", "actor": actor, "comments": payload.reason, "timestamp": datetime.now().isoformat()})
        req.approval_history = history
        uow.session.add(NotificationModel(user_role="ASSEMBLY_MANAGER", title=f"Material request rejected: {req.request_number}", message=payload.reason, link=f"/assembly/material-requests?request={req.id}"))
        await uow.commit()
        return {"id": str(req.id), "request_number": req.request_number, "status": req.status}


@router.post("/material-requests/{request_id}/warehouse-issue")
async def warehouse_issue_materials(
    request_id: str,
    payload: Optional[WarehouseIssueRequestPayload] = None,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 2.1: Warehouse approves, picks, and issues materials for an Assembly Request.
    1. Validates the request is in PENDING/Submitted status.
    2. Generates real PickTaskModel (status='COMPLETED') and MaterialIssueModel (issue_number='ISS-YYYY-XXXXXX').
    3. Allocates/deducts real MaterialStockModel on hand in PostgreSQL.
    4. Updates AssemblyOrder with material_issue_id, pick_task_id, items, and status 'MATERIAL_ISSUED'.
    5. Updates MaterialRequest status to 'ISSUED'.
    """
    async with uow:
        try:
            req_uuid = uuid.UUID(request_id)
            q = select(MaterialRequestModel).where(
                or_(MaterialRequestModel.id == req_uuid, MaterialRequestModel.request_number == request_id)
            )
        except ValueError:
            q = select(MaterialRequestModel).where(MaterialRequestModel.request_number == request_id)

        res = await uow.session.execute(q)
        req = res.scalars().first()
        if not req:
            raise HTTPException(status_code=404, detail=f"Material request '{request_id}' not found.")

        # Check existing order
        ord_res = await uow.session.execute(
            _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.material_request_id == req.id, AssemblyOrderModel.request_number == req.request_number)
            ).limit(1), current_user)
        )
        order = ord_res.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail=f"No linked Assembly Order found for request '{req.request_number}'.")

        # Prevent duplicate issue
        if req.status in ("ISSUED", "RECEIVED") or order.status in ("MATERIAL_ISSUED", "MATERIAL_READY", "IN_PROGRESS", "COMPLETED"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Materials for request '{req.request_number}' (Order '{order.order_number}') are already {req.status}.",
            )

        user_name = current_user.username if current_user and current_user.username else "Warehouse Dispatcher"
        current_year = datetime.now().year

        # 1. Generate sequential PickTaskModel (PT-YYYY-XXXXXX)
        pt_prefix = f"PT-{current_year}-"
        all_pt_res = await uow.session.execute(
            select(PickTaskModel.task_number).where(PickTaskModel.task_number.like(f"{pt_prefix}%"))
        )
        existing_pt_nums = all_pt_res.scalars().all()
        max_pt_seq = 0
        for ptn in existing_pt_nums:
            suffix = ptn.replace(pt_prefix, "")
            if suffix.isdigit():
                max_pt_seq = max(max_pt_seq, int(suffix))
        pt_number = f"{pt_prefix}{max_pt_seq + 1:06d}"

        # 2. Generate sequential MaterialIssueModel (ISS-YYYY-XXXXXX)
        iss_prefix = f"ISS-{current_year}-"
        all_iss_res = await uow.session.execute(
            select(MaterialIssueModel.issue_number).where(MaterialIssueModel.issue_number.like(f"{iss_prefix}%"))
        )
        existing_iss_nums = all_iss_res.scalars().all()
        max_iss_seq = 0
        for isn in existing_iss_nums:
            suffix = isn.replace(iss_prefix, "")
            if suffix.isdigit():
                max_iss_seq = max(max_iss_seq, int(suffix))
        issue_number = f"{iss_prefix}{max_iss_seq + 1:06d}"

        # 3. Retrieve request items
        items_res = await uow.session.execute(
            select(MaterialRequestItemModel).where(MaterialRequestItemModel.request_id == req.id)
        )
        req_items = items_res.scalars().all()

        issued_items = []
        now = datetime.now()
        for itm in req_items:
            qty_dec = Decimal(str(itm.quantity))
            # Deduct the same location balance used by Warehouse Inventory.
            # This keeps rack-level availability and aggregate material stock
            # in one transaction and prevents issuing stock that is not at a
            # real source location.
            loc_res = await uow.session.execute(
                select(InventoryLocationBalanceModel, StorageLocationModel)
                .join(StorageLocationModel, StorageLocationModel.id == InventoryLocationBalanceModel.storage_location_id)
                .where(
                    func.lower(InventoryLocationBalanceModel.material_code) == itm.material_code.lower(),
                    InventoryLocationBalanceModel.warehouse_id == (req.warehouse_id or "WH-01"),
                    InventoryLocationBalanceModel.available_quantity >= qty_dec,
                )
                .order_by(InventoryLocationBalanceModel.available_quantity.desc())
                .with_for_update()
            )
            location_row = loc_res.first()
            if not location_row:
                raise HTTPException(status_code=409, detail=f"Insufficient rack stock for {itm.material_code} in warehouse {req.warehouse_id or 'WH-01'}")
            location_balance, source_location = location_row
            location_balance.available_quantity -= qty_dec
            location_balance.quantity = max(Decimal("0"), location_balance.quantity - qty_dec)
            location_balance.updated_at = now
            issued_items.append({
                "material_code": itm.material_code,
                "material_name": itm.material_name or itm.material_code,
                "required_quantity": float(qty_dec),
                "issued_quantity": float(qty_dec),
                "received_quantity": 0.0,
                "uom": itm.uom or "PCS",
                "source_rack": source_location.location_code,
                "status": "ISSUED",
            })

            # Deduct from real MaterialStockModel if present
            stock_res = await uow.session.execute(
                select(MaterialStockModel).where(MaterialStockModel.material_code == itm.material_code)
            )
            stock = stock_res.scalars().first()
            if stock:
                stock.on_hand_quantity = max(Decimal("0"), (stock.on_hand_quantity or Decimal("0")) - qty_dec)
                stock.available_quantity = max(Decimal("0"), (stock.available_quantity or Decimal("0")) - qty_dec)
                stock.updated_at = now

        # 4. Insert PickTaskModel
        pick_task = PickTaskModel(
            id=uuid.uuid4(),
            task_number=pt_number,
            request_id=req.id,
            request_number=req.request_number,
            warehouse_id=req.warehouse_id or "WH-01",
            department="Assembly",
            items=issued_items,
            status="COMPLETED",
            destination="Assembly Production Line Staging",
            assigned_to=user_name,
            assigned_at=now,
            started_at=now,
            completed_at=now,
            completed_by=user_name,
            created_by=user_name,
            created_at=now,
        )
        uow.session.add(pick_task)
        await uow.session.flush()

        # 5. Insert MaterialIssueModel
        mat_issue = MaterialIssueModel(
            id=uuid.uuid4(),
            issue_number=issue_number,
            pick_task_id=pick_task.id,
            request_id=req.id,
            department="Assembly",
            items=issued_items,
            issued_by=user_name,
            received_by="PENDING RECEIPT",
            issued_at=now,
        )
        uow.session.add(mat_issue)
        await uow.session.flush()

        # 6. Update MaterialRequest
        req.status = "ISSUED"
        req.approved_by = user_name
        req.approved_at = now
        history = list(req.approval_history or [])
        history.append({
            "status": "ISSUED",
            "actor": user_name,
            "comments": f"Warehouse picked and issued materials under {issue_number} (Pick Task: {pt_number})",
            "timestamp": now.isoformat(),
        })
        req.approval_history = history

        # 7. Update AssemblyOrder
        order.material_issue_id = mat_issue.id
        order.pick_task_id = pick_task.id
        order.status = "MATERIAL_ISSUED"
        order.items = issued_items
        order.updated_at = now

        await uow.commit()

        logger.info(f"Warehouse issued materials {issue_number} for Assembly Order {order.order_number}")

        return {
            "status": "SUCCESS",
            "message": f"Warehouse successfully issued materials under {issue_number}",
            "issue_id": str(mat_issue.id),
            "issue_number": mat_issue.issue_number,
            "pick_task_number": pick_task.task_number,
            "request_number": req.request_number,
            "order_number": order.order_number,
            "order_status": order.status,
            "issued_by": mat_issue.issued_by,
            "issued_at": mat_issue.issued_at.isoformat(),
            "items": issued_items,
        }


def _require_receipt_inspector(user: CurrentUser) -> None:
    if user.raw_claims.get("account_role") != "SITE_ENGINEER" or not user.staff_account_id:
        raise HTTPException(403, "An assigned Site Engineer must perform the receipt inspection.")


async def _receipt_scope(session, request_id, user, *, lock=False):
    roles = set(user.roles)
    if not user.staff_account_id or not roles.intersection(
        {"ASSEMBLY", "ASSEMBLY_MANAGER", "HEAD_ADMIN", "WAREHOUSE", "WAREHOUSE_MANAGER"}
    ):
        raise HTTPException(403, "Assembly receipt inspection access is required.")
    request_query = select(MaterialRequestModel).where(MaterialRequestModel.id == request_id)
    request = await session.scalar(request_query.with_for_update() if lock else request_query)
    if not request:
        raise HTTPException(404, "Material request not found.")
    if roles.intersection({"WAREHOUSE", "WAREHOUSE_MANAGER"}):
        warehouse = user.raw_claims.get("warehouse_code")
        if warehouse and warehouse != request.warehouse_id:
            raise HTTPException(404, "Material request not found.")
    order_query = _scope_assembly_orders(
        select(AssemblyOrderModel).where(AssemblyOrderModel.material_request_id == request.id), user,
    )
    order = await session.scalar(order_query.with_for_update() if lock else order_query)
    if not order:
        raise HTTPException(404, "No linked assembly order found for this request.")
    return request, order


async def _inspection_project_unit(session, order):
    row = (await session.execute(select(AssemblyUnitModel, AssemblyProjectModel)
        .outerjoin(AssemblyProjectModel, AssemblyProjectModel.id == AssemblyUnitModel.project_id)
        .where(AssemblyUnitModel.unit_code == order.assembly_unit_code))).first()
    unit, project = row if row else (None, None)
    return {
        "unit_code": order.assembly_unit_code, "unit_name": unit.unit_name if unit else None,
        "project_id": str(project.id) if project else None,
        "project_code": project.project_code if project else None,
        "project_name": project.name if project else None,
    }


@router.get("/receipt-inspections/exceptions")
async def list_receipt_inspection_exceptions(
    response: Response, uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    roles = set(current_user.roles)
    if not current_user.staff_account_id or not roles.intersection(
        {"ASSEMBLY_MANAGER", "HEAD_ADMIN", "WAREHOUSE", "WAREHOUSE_MANAGER"}
    ):
        raise HTTPException(403, "Inspection monitoring access is required.")
    response.headers["Cache-Control"] = "no-store"
    ordered = select(inspections, func.row_number().over(
        partition_by=inspections.c.order_id,
        order_by=(inspections.c.created_at.desc(), inspections.c.id.desc()),
    ).label("rank")).subquery()
    query = _scope_assembly_orders(select(
        ordered.c.request_id, ordered.c.inspector, ordered.c.created_at, ordered.c.project_unit,
        MaterialRequestModel.request_number,
    ).join(MaterialRequestModel, MaterialRequestModel.id == ordered.c.request_id)
     .join(AssemblyOrderModel, AssemblyOrderModel.id == ordered.c.order_id)
     .where(ordered.c.rank == 1, ordered.c.status == "EXCEPTIONS"), current_user)
    if roles.intersection({"WAREHOUSE", "WAREHOUSE_MANAGER"}) and (warehouse := current_user.raw_claims.get("warehouse_code")):
        query = query.where(MaterialRequestModel.warehouse_id == warehouse)
    async with uow:
        rows = (await uow.session.execute(query.order_by(ordered.c.created_at.desc()).limit(100))).mappings()
        return [{**row, "request_id": str(row["request_id"])} for row in rows]


@router.get("/material-requests/{request_id}/receipt-inspection")
async def get_receipt_inspection(
    request_id: uuid.UUID, response: Response, uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    async with uow:
        req, order = await _receipt_scope(uow.session, request_id, current_user)
        issue = await uow.session.get(MaterialIssueModel, order.material_issue_id) if order.material_issue_id else None
        pick = await uow.session.get(PickTaskModel, order.pick_task_id) if order.pick_task_id else None
        if not issue and not pick:
            pick = await uow.session.scalar(select(PickTaskModel).where(
                PickTaskModel.request_id == req.id, PickTaskModel.department == "Assembly",
                PickTaskModel.completed_at.is_not(None),
            ).order_by(PickTaskModel.completed_at.desc()).limit(1))
        rows = (await uow.session.execute(select(inspections).where(inspections.c.order_id == order.id)
            .order_by(inspections.c.created_at.desc(), inspections.c.id.desc()))).mappings().all()
        return {
            "request_number": req.request_number, "order_number": order.order_number,
            "project_unit": await _inspection_project_unit(uow.session, order),
            "components": await issued_components(uow.session, issue.items if issue else pick.items if pick and pick.completed_at else []),
            "status": rows[0]["status"] if rows else "PENDING",
            "can_inspect": current_user.raw_claims.get("account_role") == "SITE_ENGINEER"
                and not order.started_at and (bool(issue or (pick and pick.completed_at)))
                and (not rows or rows[0]["status"] != "PASSED"),
            "history": [{
                "id": str(row["id"]), "inspector": row["inspector"], "created_at": row["created_at"].isoformat(),
                "status": row["status"], "project_unit": row["project_unit"],
                "results": [{**{k: v for k, v in line.items() if k != "photo"},
                            "has_photo": bool(line.get("photo"))} for line in row["results"]],
            } for row in rows],
        }


@router.get("/material-requests/{request_id}/receipt-inspection/{inspection_id}/evidence/{index}")
async def get_receipt_evidence(
    request_id: uuid.UUID, inspection_id: uuid.UUID, index: int,
    uow: UnitOfWork = Depends(get_uow), current_user: CurrentUser = Depends(get_current_user),
):
    async with uow:
        _, order = await _receipt_scope(uow.session, request_id, current_user)
        rows = await uow.session.scalar(select(inspections.c.results).where(
            inspections.c.id == inspection_id, inspections.c.order_id == order.id,
        ))
        if not rows or not 0 <= index < len(rows) or not rows[index].get("photo"):
            raise HTTPException(404, "Inspection photo not found.")
        header, data = rows[index]["photo"].split(",", 1)
        return Response(base64.b64decode(data), media_type=header.removeprefix("data:").split(";")[0],
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/material-requests/{request_id}/confirm-receipt")
async def confirm_assembly_material_receipt(
    request_id: uuid.UUID,
    payload: ReceiptInspection,
    request: Request,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    _require_receipt_inspector(current_user)
    async with uow:
        req, order = await _receipt_scope(uow.session, request_id, current_user, lock=True)
        saved = (await uow.session.execute(select(inspections.c.order_id, inspections.c.status,
            inspections.c.inspector_id, inspections.c.results).where(inspections.c.id == payload.submission_id))).first()
        if saved:
            if saved.order_id != order.id or str(saved.inspector_id) != current_user.staff_account_id:
                raise HTTPException(409, "Inspection submission ID is already in use.")
            sent = [item.model_dump(mode="json") for item in payload.components]
            stored = {item["key"]: item for item in saved.results}
            if (payload.exceptions != (saved.status == "EXCEPTIONS") or len(sent) != len(stored)
                or len({item["key"] for item in sent}) != len(stored)
                or any(any(stored.get(item["key"], {}).get(field) != value for field, value in item.items()) for item in sent)):
                raise HTTPException(409, "This inspection submission ID was already used with different results.")
            return {"status": saved.status, "message": "This inspection was already recorded."}
        if await latest_status(uow.session, order.id) == "PASSED":
            raise HTTPException(409, "This receipt inspection is already complete.")
        if order.started_at or order.status not in {"MATERIAL_ISSUED", "MATERIAL_READY", "APPROVED", "MATERIAL_SHORTAGE"}:
            raise HTTPException(409, "This assembly order is not awaiting a receipt inspection.")

        completed_pick = await uow.session.get(PickTaskModel, order.pick_task_id) if order.pick_task_id else None
        if not completed_pick:
            completed_pick = (await uow.session.execute(
                select(PickTaskModel)
                .where(
                    PickTaskModel.request_id == req.id,
                    PickTaskModel.department == "Assembly",
                    PickTaskModel.completed_at.is_not(None),
                )
                .order_by(PickTaskModel.completed_at.desc())
                .limit(1)
            )).scalars().first()
        if completed_pick and completed_pick.completed_at:
            req.status = "ISSUED" if req.status != "RECEIVED" else req.status
            if order.status not in ("MATERIAL_READY", "IN_PROGRESS", "COMPLETED"):
                order.status = "MATERIAL_ISSUED"
            if not order.items:
                order.items = completed_pick.items or []

        existing_receipt = await uow.session.scalar(select(AssemblyMaterialReceiptModel.id).where(
            AssemblyMaterialReceiptModel.assembly_order_id == order.id).limit(1))
        if req.status not in {"ISSUED", "RECEIVED"} and order.status != "MATERIAL_ISSUED":
            raise HTTPException(409, "Warehouse must issue the materials before inspection.")

        user_name = current_user.username if current_user and current_user.username else "Assembly Operator"
        now = datetime.now()

        if not order.material_issue_id and completed_pick and completed_pick.completed_at:
            # Older picking records were completed without creating the issue
            # ledger row. Reconstruct it from the completed physical pick so
            # Assembly can confirm receipt without manual database repair.
            issue_now = datetime.now()
            material_issue = MaterialIssueModel(
                id=uuid.uuid4(),
                issue_number=f"ISS-{issue_now.year}-{uuid.uuid4().hex[:6].upper()}",
                pick_task_id=completed_pick.id,
                request_id=req.id,
                department="Assembly",
                items=[{**item, "issued_quantity": item.get("issued_quantity") or item.get("picked_quantity")}
                       for item in completed_pick.items or []],
                issued_by=completed_pick.completed_by or "Warehouse Operator",
                received_by="PENDING RECEIPT",
                issued_at=issue_now,
            )
            uow.session.add(material_issue)
            await uow.session.flush()
            order.material_issue_id = material_issue.id
        if not order.material_issue_id:
            raise HTTPException(status_code=400, detail="No persisted warehouse Material Issue is linked to this production order")
        issue_rec = await uow.session.get(MaterialIssueModel, order.material_issue_id)
        if not issue_rec or issue_rec.request_id != req.id:
            raise HTTPException(status_code=404, detail="Linked Material Issue record was not found")

        components = await issued_components(uow.session, issue_rec.items)
        results = validate_results(components, payload)
        required_lines = _group_material_lines(order.items)
        if not payload.exceptions and (not required_lines or any(
            Decimal(str(_material_fulfillment(item["material_code"], item.get("required_quantity", 0), [], issue_rec.items)["issued_quantity"] or 0))
            < Decimal(str(item.get("required_quantity", 0))) for item in required_lines
        )):
            raise HTTPException(409, "Warehouse has not issued every quantity required by this order.")
        values = inspection_values(payload, order, req, issue_rec, current_user,
                                   await _inspection_project_unit(uow.session, order), results)
        await uow.session.execute(inspections.insert().values(**values))
        request.state.audit_action = "PREASSEMBLY_QC_EXCEPTIONS" if payload.exceptions else "PREASSEMBLY_QC_PASSED"
        if payload.exceptions:
            order.status = "MATERIAL_ISSUED"
            req.approval_history = [*(req.approval_history or []), {
                "status": "QC_EXCEPTIONS", "actor": user_name,
                "comments": "Pre-assembly exceptions recorded. Materials are held for Warehouse review.",
                "timestamp": now.isoformat(),
            }]
            uow.session.add(NotificationModel(
                user_role="WAREHOUSE", title=f"Pre-assembly QC exceptions: {req.request_number}",
                message="Review the failed components before arranging repair, return or replacement.",
                link="/inventory?tab=picking",
            ))
            await uow.commit()
            return {"status": "EXCEPTIONS", "message": "Inspection exceptions recorded. Production remains blocked."}
        if existing_receipt:
            if any(Decimal(str(item.get("received_quantity") or 0)) < Decimal(str(item.get("required_quantity") or 0))
                   for item in required_lines):
                raise HTTPException(409, "An earlier short receipt must be reconciled by Warehouse before reinspection.")
            order.status = "MATERIAL_READY"
            await uow.commit()
            return {"status": "PASSED", "message": "Pre-assembly QC passed for the existing receipt."}

        # Update order item lines with actual received quantities
        updated_items = []
        for itm in _group_material_lines(order.items):
            code = itm.get("material_code")
            issued_qty = _material_fulfillment(code, itm.get("required_quantity", 0), [], issue_rec.items)["issued_quantity"]
            if issued_qty is None:
                raise HTTPException(status_code=422, detail=f"Warehouse issued quantity for {code} is missing. Receipt cannot use requested quantity.")
            received_qty = issued_qty
            scans = {line["issued_qr"] for line in results if line["material_code"] == code and not line["parent_qr"] and line["issued_qr"]}
            receipt_scan = next(iter(scans)) if len(scans) == 1 else None
            itm_copy = dict(itm)
            itm_copy["issued_quantity"] = issued_qty
            itm_copy["received_quantity"] = received_qty
            itm_copy["status"] = "RECEIVED"
            updated_items.append(itm_copy)
            received_decimal = Decimal(str(received_qty))
            if received_decimal > Decimal(str(issued_qty)):
                raise HTTPException(status_code=422, detail=f"Received quantity for {code} exceeds issued quantity")
            uow.session.add(AssemblyMaterialReceiptModel(
                id=uuid.uuid4(), assembly_order_id=order.id, material_issue_id=order.material_issue_id,
                material_code=code, material_qr=receipt_scan if receipt_scan and len(receipt_scan) <= 128 else None,
                issued_quantity=Decimal(str(issued_qty)), received_quantity=received_decimal,
                uom=itm.get("uom", "PCS"), received_by=user_name, received_at=now,
                remarks="Passed mandatory pre-assembly QC.",
            ))

        # Update AssemblyOrder
        order.items = updated_items
        order.material_received_by = user_name
        order.material_received_at = now
        materials_ready = bool(updated_items) and all(float(item.get("received_quantity", 0)) >= float(item.get("required_quantity", 0)) for item in updated_items)
        order.status = "MATERIAL_READY" if materials_ready else "MATERIAL_SHORTAGE"
        order.updated_at = now

        # Update MaterialRequest
        req.status = "RECEIVED"
        history = list(req.approval_history or [])
        history.append({
            "status": "RECEIVED",
            "actor": user_name,
            "comments": f"Materials confirmed received physically at Assembly for Order {order.order_number}",
            "timestamp": now.isoformat(),
        })
        req.approval_history = history
        if not materials_ready:
            uow.session.add(NotificationModel(
                user_role="WAREHOUSE", title=f"Assembly receipt shortage: {req.request_number}",
                message=f"Assembly reported a quantity shortage or mismatch for {req.request_number}.", link="/inventory?tab=requests",
            ))

        # Update MaterialIssue record if present
        if order.material_issue_id:
            iss_res = await uow.session.execute(
                select(MaterialIssueModel).where(MaterialIssueModel.id == order.material_issue_id)
            )
            issue_rec = iss_res.scalars().first()
            if issue_rec:
                issue_rec.received_by = user_name

        try:
            await uow.commit()
        except IntegrityError as exc:
            await uow.session.rollback()
            if "assembly_material_receipt" in str(exc.orig):
                raise HTTPException(409, "Material receipt is already recorded. Refresh the request before retrying.") from exc
            raise

        logger.info(f"Assembly Order {order.order_number} confirmed material receipt by {user_name}")

        return {
            "status": "SUCCESS",
            "message": f"Material receipt confirmed for Assembly Order {order.order_number}. " + ("Order is now ready for production." if materials_ready else "Materials are short; production is blocked."),
            "order_number": order.order_number,
            "order_status": order.status,
            "request_number": req.request_number,
            "material_received_by": order.material_received_by,
            "material_received_at": order.material_received_at.isoformat(),
            "items": updated_items,
        }


# ==============================================================================
# STEP 3: SIMPLE ASSEMBLY PRODUCTION
# ==============================================================================
@router.get("/production/orders")
async def list_production_orders(
    search: Optional[str] = Query(None, description="Search by order number or product"),
    status: Optional[str] = Query(None, description="Filter by status"),
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 3.1: List Assembly Production orders.
    Shows:
    - Production/Assembly Order Number
    - Product Code and Name
    - Target Quantity
    - Produced Quantity
    - Status
    - Action availability (can_start if MATERIAL_READY, can_complete if IN_PRODUCTION)
    """
    async with uow:
        query = _scope_assembly_orders(
            select(AssemblyOrderModel).order_by(AssemblyOrderModel.created_at.desc()), current_user
        )

        if search:
            sterm = f"%{search.strip()}%"
            query = query.where(
                or_(
                    AssemblyOrderModel.order_number.ilike(sterm),
                    AssemblyOrderModel.product_name.ilike(sterm),
                    AssemblyOrderModel.product_code.ilike(sterm),
                )
            )

        res = await uow.session.execute(query)
        orders = res.scalars().all()
        source_codes = await _order_source_material_codes(uow.session, orders)

        rejected_order_ids = await _rejected_order_ids(uow.session, orders)
        results = []
        for o in orders:
            effective_status = "REJECTED" if o.id in rejected_order_ids else o.status
            st_filter = (status or "ALL").strip().upper()
            accepted = {"READY": {"MATERIAL_READY"}, "IN_PRODUCTION": {"IN_PRODUCTION", "IN-PROGRESS", "RUNNING"}, "COMPLETED": {"QC_PENDING", "COMPLETED", "CLOSED"}}.get(st_filter, {st_filter})
            if st_filter != "ALL" and effective_status not in accepted:
                continue
            qc_status = await latest_status(uow.session, o.id)
            can_start = effective_status == "MATERIAL_READY" and qc_status == "PASSED"
            can_complete = effective_status in ("IN_PRODUCTION", "IN-PROGRESS", "RUNNING")
            results.append({
                "id": str(o.id),
                "order_number": o.order_number,
                "assembly_unit_code": o.assembly_unit_code,
                "product_code": o.product_code or "",
                "source_package_codes": source_codes.get(o.id, []),
                "product_name": o.product_name,
                "target_quantity": float(o.planned_quantity),
                "produced_quantity": float(o.completed_quantity),
                "rejected_quantity": float(o.rejected_quantity),
                "uom": o.uom or "PCS",
                "status": effective_status,
                "priority": o.priority,
                "required_date": o.required_date.isoformat() if o.required_date else None,
                "assigned_line": o.assigned_line,
                "assigned_operator": o.assigned_operator,
                "material_request_number": o.request_number,
                "can_start": can_start,
                "preassembly_qc_status": qc_status or ("LEGACY" if o.started_at else "PENDING"),
                "can_complete": can_complete,
                "traceability_required": bool(o.traceability_required),
                "started_at": o.started_at.isoformat() if o.started_at else None,
                "completed_at": o.completed_at.isoformat() if o.completed_at else None,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            })

        return results


@router.post("/orders/{order_id}/start-production")
async def start_production(
    order_id: str,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 3.2: Start Production on an Assembly Order.
    Requires that materials have been received (status is MATERIAL_READY).
    Transitions status to 'IN_PRODUCTION' and records started_at in PostgreSQL.
    """
    async with uow:
        try:
            ord_uuid = uuid.UUID(order_id)
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.id == ord_uuid, AssemblyOrderModel.order_number == order_id)
            ), current_user)
        except ValueError:
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == order_id), current_user)

        res = await uow.session.execute(q.with_for_update())
        order = res.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail=f"Assembly Order '{order_id}' not found.")
        _require_assembly_unit(order, current_user)

        qc_status = await latest_status(uow.session, order.id)
        if qc_status != "PASSED":
            detail = ("Resolve and reinspect the failed components first." if qc_status == "EXCEPTIONS"
                      else "Complete the pre-assembly quality inspection in Confirm Receipt first.")
            raise HTTPException(409, f"Production is blocked. {detail}")

        # Require materials confirmed received
        if order.status != "MATERIAL_READY":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot start production: Required materials have not been confirmed as received yet (current status: '{order.status}'). Please confirm material receipt first.",
            )

        # Orders with an Assembly receipt that cites an original batch QR enter
        # the verified-consumption workflow. Legacy receipts without a resolvable
        # batch QR remain on the existing compatibility path.
        if not order.traceability_required:
            receipt_rows = (await uow.session.execute(
                select(AssemblyMaterialReceiptModel).where(
                    AssemblyMaterialReceiptModel.assembly_order_id == order.id,
                    AssemblyMaterialReceiptModel.material_qr.is_not(None),
                )
            )).scalars().all()
            for receipt in receipt_rows:
                scanned_identity = (receipt.material_qr or "").strip()
                if not scanned_identity:
                    continue
                original_qr_id = await uow.session.scalar(
                    select(GrnBatchQrModel.id).where(
                        func.upper(func.trim(GrnBatchQrModel.item_code)) == receipt.material_code.strip().upper(),
                        GrnBatchQrModel.batch_id.is_not(None),
                        or_(
                            GrnBatchQrModel.qr_code == scanned_identity,
                            GrnBatchQrModel.qr_payload == scanned_identity,
                        ),
                    ).limit(1)
                )
                if original_qr_id:
                    order.traceability_required = True
                    break

        operator_name = (
            current_user.username
            if current_user and current_user.username
            else "Assembly Operator"
        )
        now = datetime.now()

        order.status = "IN_PRODUCTION"
        order.started_at = now
        order.assigned_operator = operator_name
        order.updated_at = now

        await uow.commit()

        logger.info(f"Assembly Order {order.order_number} started production by {operator_name}")

        return {
            "status": "SUCCESS",
            "message": f"Production started for Order {order.order_number}.",
            "order_id": str(order.id),
            "order_number": order.order_number,
            "order_status": order.status,
            "started_at": order.started_at.isoformat(),
            "assigned_operator": order.assigned_operator,
            "target_quantity": float(order.planned_quantity),
            "produced_quantity": float(order.completed_quantity),
        }


class MaterialConsumptionPayload(BaseModel):
    material_code: str = Field(..., min_length=1, max_length=64)
    grn_batch_id: uuid.UUID | None = None
    component_putaway_id: uuid.UUID | None = None
    material_qr: str = Field(..., min_length=1, max_length=128)
    actual_consumed: Decimal = Field(..., gt=0, max_digits=18, decimal_places=4)
    uom: str = Field(..., min_length=1, max_length=32)
    idempotency_key: str = Field(..., min_length=1, max_length=128)


def _consumption_event_response(event: AssemblyMaterialConsumptionEventModel, remaining: Decimal) -> dict:
    return {
        "consumption_event_id": str(event.id),
        "assembly_order_id": str(event.assembly_order_id),
        "material_code": event.material_code,
        "grn_batch_id": str(event.grn_batch_id) if event.grn_batch_id else None,
        "component_putaway_id": str(event.component_putaway_id) if event.component_putaway_id else None,
        "original_material_qr_reference": event.material_qr,
        "consumed_quantity": float(event.actual_consumed),
        "uom": event.uom,
        "consumed_at": event.consumed_at.isoformat(),
        "authorized_operator": event.recorded_by,
        "idempotency_key": event.idempotency_key,
        "remaining_quantity": float(max(Decimal("0"), remaining)),
        "traceability_status": "VERIFIED",
    }


def _consumption_lot(grn_batch_id, component_putaway_id):
    if component_putaway_id:
        movement = PutawayMovementModel.__table__.alias("component_source")
        lot = select(movement.c.batch_lot).where(movement.c.id == component_putaway_id).scalar_subquery()
        return AssemblyMaterialConsumptionEventModel.component_putaway_id.in_(
            select(PutawayMovementModel.id).where(PutawayMovementModel.batch_lot == lot)
        )
    return AssemblyMaterialConsumptionEventModel.grn_batch_id == grn_batch_id


async def _consumption_batch_number(session, event):
    if event.component_putaway_id:
        return await session.scalar(select(PutawayMovementModel.batch_lot).where(
            PutawayMovementModel.id == event.component_putaway_id))
    return await session.scalar(select(GrnBatchModel.batch_number).where(GrnBatchModel.id == event.grn_batch_id))


async def _remaining_for_consumption_event(session, event: AssemblyMaterialConsumptionEventModel) -> Decimal:
    order = await session.get(AssemblyOrderModel, event.assembly_order_id)
    if order is None or not order.pick_task_id or not order.material_issue_id:
        return Decimal("0")
    pick_task = await session.get(PickTaskModel, order.pick_task_id)
    material_issue = (await session.execute(select(
        MaterialIssueModel.id, MaterialIssueModel.pick_task_id, MaterialIssueModel.issue_number
    ).where(MaterialIssueModel.id == order.material_issue_id))).first()
    batch_number = await _consumption_batch_number(session, event)
    receipt = await session.scalar(select(AssemblyMaterialReceiptModel).where(
        AssemblyMaterialReceiptModel.assembly_order_id == order.id,
        AssemblyMaterialReceiptModel.material_issue_id == order.material_issue_id,
        func.upper(func.trim(AssemblyMaterialReceiptModel.material_code)) == event.material_code.upper(),
    ))
    if not pick_task or not material_issue or not batch_number or not receipt:
        return Decimal("0")

    issued = await session.scalar(select(func.coalesce(func.sum(InventoryMovementHistoryModel.quantity), 0)).where(
        func.upper(func.trim(InventoryMovementHistoryModel.movement_type)) == "TAKEAWAY",
        func.upper(func.trim(InventoryMovementHistoryModel.to_location)) == "ASSEMBLY",
        func.upper(func.trim(InventoryMovementHistoryModel.material_code)) == event.material_code.upper(),
        InventoryMovementHistoryModel.batch_lot == batch_number,
        InventoryMovementHistoryModel.reference_document == pick_task.task_number,
    )) or Decimal("0")
    batch_consumed = await session.scalar(select(func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)).where(
        AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
        _consumption_lot(event.grn_batch_id, event.component_putaway_id),
        func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == event.material_code.upper(),
    )) or Decimal("0")
    material_consumed = await session.scalar(select(func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)).where(
        AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
        func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == event.material_code.upper(),
    )) or Decimal("0")
    returned = Decimal("0")
    if session.bind.dialect.name == "postgresql":
        has_returns_table = await session.scalar(text("SELECT to_regclass('public.material_return') IS NOT NULL"))
        if has_returns_table:
            returned = await session.scalar(text("""
                SELECT coalesce(sum(returned_quantity), 0) FROM material_return
                 WHERE issue_number = :issue_number
                   AND upper(trim(status)) = 'PROCESSED'
                   AND upper(trim(material_code)) = upper(trim(:material_code))
                   AND batch_number = :batch_number
            """), {"issue_number": material_issue.issue_number, "material_code": event.material_code,
                  "batch_number": batch_number}) or Decimal("0")
    batch_remaining = Decimal(str(issued)) - Decimal(str(batch_consumed)) - Decimal(str(returned))
    receipt_remaining = Decimal(str(receipt.received_quantity)) - Decimal(str(material_consumed))
    return max(Decimal("0"), min(batch_remaining, receipt_remaining))


def _require_assembly_traceability_role(current_user: CurrentUser) -> None:
    if not {role.upper() for role in (current_user.roles or [])}.intersection(
        {"ASSEMBLY", "ASSEMBLY_MANAGER", "ASSEMBLY_OPERATOR", "ADMIN", "SUPERUSER"}
    ):
        raise HTTPException(status_code=403, detail="Assembly access is required")


async def _get_assembly_traceability_order(session, order_id: str, current_user: CurrentUser):
    try:
        order_uuid = uuid.UUID(order_id)
        query = _scope_assembly_orders(select(AssemblyOrderModel).where(
            or_(AssemblyOrderModel.id == order_uuid, AssemblyOrderModel.order_number == order_id)
        ), current_user)
    except ValueError:
        query = _scope_assembly_orders(select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == order_id), current_user)
    order = (await session.execute(query)).scalars().first()
    if order is None:
        raise HTTPException(status_code=404, detail="Assembly order not found")
    return order


@router.get("/orders/{order_id}/material-consumption")
async def get_material_consumption_history(
    order_id: str,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return separate verified consumption events and completion readiness."""
    _require_assembly_traceability_role(current_user)
    async with uow:
        order = await _get_assembly_traceability_order(uow.session, order_id, current_user)
        events = (await uow.session.execute(
            select(AssemblyMaterialConsumptionEventModel)
            .where(AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id)
            .order_by(AssemblyMaterialConsumptionEventModel.consumed_at.desc())
        )).scalars().all()
        totals: dict[str, Decimal] = {}
        for event in events:
            code = event.material_code.strip().upper()
            totals[code] = totals.get(code, Decimal("0")) + Decimal(str(event.actual_consumed))
        requirements = []
        for item in order.items or []:
            if not isinstance(item, dict) or not item.get("material_code"):
                continue
            code = str(item["material_code"]).strip()
            if code.upper() not in {entry["material_code"].upper() for entry in requirements}:
                requirements.append({"material_code": code, "material_name": item.get("material_name") or code,
                                     "verified_consumed": float(totals.get(code.upper(), Decimal("0")))})
        required = bool(order.traceability_required)
        missing = [entry["material_code"] for entry in requirements if entry["verified_consumed"] <= 0]
        return {
            "assembly_order_id": str(order.id), "traceability_required": required,
            "traceability_status": "VERIFIED" if required and not missing else ("INCOMPLETE" if required else "LEGACY"),
            "missing_material_codes": missing if required else [],
            "can_complete": not (required and bool(missing)),
            "events": [{
                "consumption_event_id": str(event.id), "material_code": event.material_code,
                "grn_batch_id": str(event.grn_batch_id) if event.grn_batch_id else None,
                "component_putaway_id": str(event.component_putaway_id) if event.component_putaway_id else None,
                "batch_number": await _consumption_batch_number(uow.session, event),
                "material_qr": event.material_qr, "consumed_quantity": float(event.actual_consumed),
                "uom": event.uom, "consumed_at": event.consumed_at.isoformat(),
                "recorded_by": event.recorded_by, "status": "VERIFIED",
            } for event in events],
        }


async def _verify_component_consumption(session, order, child_qr):
    code = child_qr.payload
    if not any(isinstance(item, dict) and item.get("material_code") == code for item in order.items or []):
        raise HTTPException(409, "This sub-material is not assigned to the selected Assembly order")
    task = await session.get(PickTaskModel, order.pick_task_id) if order.pick_task_id else None
    issue = await session.scalar(select(MaterialIssueModel.id).where(
        MaterialIssueModel.id == order.material_issue_id, MaterialIssueModel.pick_task_id == order.pick_task_id,
    )) if order.material_issue_id else None
    if not task or not issue:
        raise HTTPException(409, "Order has no linked Warehouse pick and issue records")
    receipt = await session.scalar(select(AssemblyMaterialReceiptModel).where(
        AssemblyMaterialReceiptModel.assembly_order_id == order.id,
        AssemblyMaterialReceiptModel.material_issue_id == issue,
        AssemblyMaterialReceiptModel.material_code == code,
    ))
    if not receipt:
        raise HTTPException(409, "Assembly has not confirmed receipt of this sub-material")

    warehouse_issue = (select(InventoryMovementHistoryModel.id).where(
        InventoryMovementHistoryModel.movement_type == "TAKEAWAY",
        InventoryMovementHistoryModel.to_location == "ASSEMBLY",
        InventoryMovementHistoryModel.reference_document == task.task_number,
        InventoryMovementHistoryModel.material_code == code,
        InventoryMovementHistoryModel.material_qr == code,
        InventoryMovementHistoryModel.batch_lot == PutawayMovementModel.batch_lot,
    )).exists()
    sources = (await session.scalars(select(PutawayMovementModel).where(
        PutawayMovementModel.material_package_qr_id == child_qr.id,
        PutawayMovementModel.material_code == code, warehouse_issue,
    ).order_by(PutawayMovementModel.confirmed_at, PutawayMovementModel.id))).all()
    if not sources:
        raise HTTPException(409, "This Child QR was not issued to the selected Assembly order")
    result = None
    for source in sources:
        event = AssemblyMaterialConsumptionEventModel(
            assembly_order_id=order.id, material_code=code, component_putaway_id=source.id,
        )
        remaining = await _remaining_for_consumption_event(session, event)
        issued = await session.scalar(select(func.sum(InventoryMovementHistoryModel.quantity)).where(
            InventoryMovementHistoryModel.movement_type == "TAKEAWAY",
            InventoryMovementHistoryModel.to_location == "ASSEMBLY",
            InventoryMovementHistoryModel.reference_document == task.task_number,
            InventoryMovementHistoryModel.material_code == code,
            InventoryMovementHistoryModel.material_qr == code,
            InventoryMovementHistoryModel.batch_lot == source.batch_lot,
        ))
        consumed = await session.scalar(select(func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0))
            .where(AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
                   AssemblyMaterialConsumptionEventModel.material_code == code, _consumption_lot(None, source.id)))
        result = {
            "material_code": code, "material_name": child_qr.name or code,
            "grn_batch_id": None, "component_putaway_id": str(source.id), "batch_number": source.batch_lot,
            "material_qr": code, "quantity_issued": float(issued), "quantity_received": float(receipt.received_quantity),
            "quantity_already_consumed": float(consumed), "remaining_quantity": float(remaining),
            "uom": receipt.uom, "verified": True,
        }
        if remaining > 0:
            break
    return result


@router.get("/orders/{order_id}/material-consumption/verify")
async def verify_material_consumption_qr(
    order_id: str,
    scanned_qr: str = Query(..., min_length=1, max_length=2048),
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Resolve only a persisted original GRN QR with order-specific issue evidence."""
    _require_assembly_traceability_role(current_user)
    async with uow:
        order = await _get_assembly_traceability_order(uow.session, order_id, current_user)
        if order.status not in ("IN_PRODUCTION", "IN-PROGRESS", "RUNNING"):
            raise HTTPException(status_code=409, detail="Order must be in production to verify material")
        child_qr = await find_registered_material_qr(uow.session, scanned_qr.strip())
        if child_qr and child_qr.kind == "CHILD":
            return await _verify_component_consumption(uow.session, order, child_qr)

        # GRN labels encode a descriptive payload. Resolve its material and lot
        # fields back to the already persisted QR row, then submit that canonical
        # identity to Phase 2A; never treat the scanned text as a new identity.
        scanned_value = scanned_qr.strip()
        qr = await uow.session.scalar(select(GrnBatchQrModel).where(GrnBatchQrModel.qr_code == scanned_value))
        if qr is None:
            material_match = re.search(r"^Material Code:\s*(.+?)\s*$", scanned_value, re.IGNORECASE | re.MULTILINE)
            batch_match = re.search(r"^Batch Number:\s*(.+?)\s*$", scanned_value, re.IGNORECASE | re.MULTILINE)
            if material_match and batch_match:
                qr = await uow.session.scalar(
                    select(GrnBatchQrModel)
                    .join(GrnBatchModel, GrnBatchModel.id == GrnBatchQrModel.batch_id)
                    .join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
                    .where(
                        func.upper(func.trim(GrnBatchQrModel.item_code)) == material_match.group(1).strip().upper(),
                        func.upper(func.trim(GrnBatchModel.batch_number)) == batch_match.group(1).strip().upper(),
                    )
                )
        if qr is None:
            raise HTTPException(status_code=404, detail="This is not a recognized original material QR")
        code = (qr.item_code or "").strip()
        line = next((entry for entry in (order.items or []) if isinstance(entry, dict)
                     and str(entry.get("material_code") or "").strip().casefold() == code.casefold()), None)
        if line is None:
            raise HTTPException(status_code=409, detail="This material is not assigned to the selected Assembly order")
        if not order.pick_task_id or not order.material_issue_id:
            raise HTTPException(status_code=409, detail="Order has no linked Warehouse pick and issue records")
        task = await uow.session.get(PickTaskModel, order.pick_task_id)
        issue = (await uow.session.execute(select(MaterialIssueModel.issue_number).where(
            MaterialIssueModel.id == order.material_issue_id,
            MaterialIssueModel.pick_task_id == order.pick_task_id))).first()
        if not task or not issue:
            raise HTTPException(status_code=409, detail="Order's linked Warehouse issue is invalid")
        batch = (await uow.session.execute(select(GrnBatchModel.batch_number, GrnLineModel.material_name)
            .join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
            .where(GrnBatchModel.id == qr.batch_id, func.upper(func.trim(GrnLineModel.item_code)) == code.upper()))).first()
        if not batch:
            raise HTTPException(status_code=409, detail="GRN batch does not match the material QR")
        receipt = await uow.session.scalar(select(AssemblyMaterialReceiptModel).where(
            AssemblyMaterialReceiptModel.assembly_order_id == order.id,
            AssemblyMaterialReceiptModel.material_issue_id == order.material_issue_id,
            func.upper(func.trim(AssemblyMaterialReceiptModel.material_code)) == code.upper()))
        if not receipt:
            raise HTTPException(status_code=409, detail="Assembly has not confirmed receipt of this material")
        issued = await uow.session.scalar(select(func.coalesce(func.sum(InventoryMovementHistoryModel.quantity), 0)).where(
            func.upper(func.trim(InventoryMovementHistoryModel.movement_type)) == "TAKEAWAY",
            func.upper(func.trim(InventoryMovementHistoryModel.to_location)) == "ASSEMBLY",
            func.upper(func.trim(InventoryMovementHistoryModel.material_code)) == code.upper(),
            InventoryMovementHistoryModel.batch_lot == batch.batch_number,
            InventoryMovementHistoryModel.reference_document == task.task_number)) or Decimal("0")
        if issued <= 0:
            raise HTTPException(status_code=409, detail="This GRN batch was not issued to the selected Assembly order")
        consumed = await uow.session.scalar(select(func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)).where(
            AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
            AssemblyMaterialConsumptionEventModel.grn_batch_id == qr.batch_id,
            func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == code.upper())) or Decimal("0")
        material_consumed = await uow.session.scalar(select(func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)).where(
            AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
            func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == code.upper())) or Decimal("0")
        remaining = max(Decimal("0"), min(Decimal(str(issued)) - Decimal(str(consumed)),
                                           Decimal(str(receipt.received_quantity)) - Decimal(str(material_consumed))))
        name = await uow.session.scalar(select(MaterialModel.material_name).where(MaterialModel.material_code == code))
        return {"material_code": code, "material_name": name or (batch.material_name or code),
                "grn_batch_id": str(qr.batch_id), "batch_number": batch.batch_number,
                "material_qr": qr.qr_code, "quantity_issued": float(issued),
                "quantity_received": float(receipt.received_quantity), "quantity_already_consumed": float(consumed),
                "remaining_quantity": float(remaining), "uom": receipt.uom, "verified": True}


@router.post("/orders/{order_id}/material-consumption", status_code=201)
async def record_material_consumption(
    order_id: str,
    payload: MaterialConsumptionPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Record an idempotent actual-consumption event against an original GRN QR."""
    if not {role.upper() for role in (current_user.roles or [])}.intersection(
        {"ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER"}
    ):
        raise HTTPException(status_code=403, detail="Only authorized Assembly operators can record consumption")

    material_code = payload.material_code.strip()
    material_qr = payload.material_qr.strip()
    uom = payload.uom.strip()
    idempotency_key = payload.idempotency_key.strip()
    if not material_code or not material_qr or not uom or not idempotency_key:
        raise HTTPException(status_code=422, detail="Material, original QR, UOM, and idempotency key are required")
    if (payload.grn_batch_id is None) == (payload.component_putaway_id is None):
        raise HTTPException(422, "Provide exactly one verified warehouse source for the original QR")

    async with uow:
        try:
            order_uuid = uuid.UUID(order_id)
            order_query = _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.id == order_uuid, AssemblyOrderModel.order_number == order_id)
            ), current_user)
        except ValueError:
            order_query = _scope_assembly_orders(select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == order_id), current_user)

        order = (await uow.session.execute(order_query.with_for_update())).scalars().first()
        if order is None:
            raise HTTPException(status_code=404, detail=f"Assembly Order '{order_id}' not found")
        _require_assembly_unit(order, current_user)

        # A retried request returns the already-recorded event if every identity
        # and quantity field matches; reuse of a key for different data conflicts.
        existing = await uow.session.scalar(select(AssemblyMaterialConsumptionEventModel).where(
            AssemblyMaterialConsumptionEventModel.idempotency_key == idempotency_key
        ))
        if existing:
            same_request = (
                existing.assembly_order_id == order.id
                and existing.material_code.strip().casefold() == material_code.casefold()
                and existing.grn_batch_id == payload.grn_batch_id
                and existing.component_putaway_id == payload.component_putaway_id
                and existing.material_qr == material_qr
                and existing.actual_consumed == payload.actual_consumed
                and existing.uom.strip().casefold() == uom.casefold()
            )
            if not same_request:
                raise HTTPException(status_code=409, detail="Idempotency key was already used for a different consumption transaction")
            remaining = await _remaining_for_consumption_event(uow.session, existing)
            return _consumption_event_response(existing, remaining)

        if order.status not in ("IN_PRODUCTION", "IN-PROGRESS", "RUNNING"):
            raise HTTPException(status_code=409, detail=f"Order must be in production before recording consumption (status: {order.status})")

        item = next((line for line in (order.items or []) if isinstance(line, dict)
                     and str(line.get("material_code") or "").strip().casefold() == material_code.casefold()), None)
        if item is None:
            raise HTTPException(status_code=422, detail="Material is not listed on this Assembly Order or as an authorized substitution")

        if not order.pick_task_id or not order.material_issue_id:
            raise HTTPException(status_code=409, detail="Order has no linked Warehouse pick and issue records")
        pick_task = await uow.session.get(PickTaskModel, order.pick_task_id)
        material_issue = (await uow.session.execute(select(
            MaterialIssueModel.id, MaterialIssueModel.pick_task_id, MaterialIssueModel.issue_number
        ).where(MaterialIssueModel.id == order.material_issue_id))).first()
        if not pick_task or not material_issue or material_issue.pick_task_id != pick_task.id:
            raise HTTPException(status_code=409, detail="Order's linked Warehouse issue is invalid")

        qr_row_id = None
        if payload.component_putaway_id:
            child_qr = await find_registered_material_qr(uow.session, material_qr)
            if not child_qr or child_qr.kind != "CHILD" or child_qr.payload != material_code:
                raise HTTPException(422, "Scan the exact original Child QR for this sub-material")
            verified = await _verify_component_consumption(uow.session, order, child_qr)
            if verified["component_putaway_id"] != str(payload.component_putaway_id):
                raise HTTPException(409, "The verified component source changed. Scan the Child QR again.")
            batch_number = verified["batch_number"]
        else:
            qr_row = await uow.session.scalar(select(GrnBatchQrModel).where(
                GrnBatchQrModel.qr_code == material_qr,
                GrnBatchQrModel.batch_id == payload.grn_batch_id,
                func.upper(func.trim(GrnBatchQrModel.item_code)) == material_code.upper(),
            ).with_for_update())
            if qr_row is None:
                raise HTTPException(status_code=422, detail="Original material QR does not match the supplied GRN batch and material")
            batch = (await uow.session.execute(
                select(GrnBatchModel.batch_number, GrnLineModel.item_code)
                .join(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
                .where(GrnBatchModel.id == payload.grn_batch_id).with_for_update()
            )).first()
            if batch is None or batch.item_code.strip().casefold() != material_code.casefold():
                raise HTTPException(status_code=422, detail="GRN batch does not belong to this material")
            qr_row_id, batch_number = qr_row.id, batch.batch_number

        receipt = await uow.session.scalar(select(AssemblyMaterialReceiptModel).where(
            AssemblyMaterialReceiptModel.assembly_order_id == order.id,
            AssemblyMaterialReceiptModel.material_issue_id == material_issue.id,
            func.upper(func.trim(AssemblyMaterialReceiptModel.material_code)) == material_code.upper(),
        ).with_for_update())
        if receipt is None:
            raise HTTPException(status_code=409, detail="Assembly has not confirmed receipt of this material")
        if uom.casefold() != receipt.uom.strip().casefold():
            raise HTTPException(status_code=422, detail=f"Consumption UOM must match the Assembly receipt UOM ({receipt.uom})")

        movements = (await uow.session.execute(select(
            InventoryMovementHistoryModel.quantity, InventoryMovementHistoryModel.uom
        ).where(
            func.upper(func.trim(InventoryMovementHistoryModel.movement_type)) == "TAKEAWAY",
            func.upper(func.trim(InventoryMovementHistoryModel.to_location)) == "ASSEMBLY",
            func.upper(func.trim(InventoryMovementHistoryModel.material_code)) == material_code.upper(),
            InventoryMovementHistoryModel.batch_lot == batch_number,
            InventoryMovementHistoryModel.reference_document == pick_task.task_number,
            InventoryMovementHistoryModel.material_qr == material_qr if payload.component_putaway_id else True,
        ).with_for_update())).all()
        if not movements:
            raise HTTPException(status_code=409, detail="This GRN batch was not issued to the linked Assembly order")
        if any((movement.uom or "").strip().casefold() != uom.casefold() for movement in movements):
            raise HTTPException(status_code=422, detail="Warehouse issue UOM does not match the consumption UOM")
        issued_quantity = sum((Decimal(str(movement.quantity)) for movement in movements), Decimal("0"))

        existing_batch_consumed = await uow.session.scalar(select(
            func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)
        ).where(
            AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
            func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == material_code.upper(),
            _consumption_lot(payload.grn_batch_id, payload.component_putaway_id),
        )) or Decimal("0")
        existing_material_consumed = await uow.session.scalar(select(
            func.coalesce(func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed), 0)
        ).where(
            AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
            func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code)) == material_code.upper(),
        )) or Decimal("0")
        received_quantity = Decimal(str(receipt.received_quantity))
        batch_remaining = issued_quantity - Decimal(str(existing_batch_consumed))
        receipt_remaining = received_quantity - Decimal(str(existing_material_consumed))

        # The DB trigger also accounts for processed batch returns and serializes
        # order writes. This application check gives the operator a useful limit.
        if uow.session.bind.dialect.name == "postgresql":
            has_returns_table = await uow.session.scalar(text("SELECT to_regclass('public.material_return') IS NOT NULL"))
            if has_returns_table:
                returned = await uow.session.scalar(text("""
                    SELECT coalesce(sum(returned_quantity), 0)
                    FROM material_return
                    WHERE issue_number = :issue_number
                      AND upper(trim(status)) = 'PROCESSED'
                      AND upper(trim(material_code)) = upper(trim(:material_code))
                      AND batch_number = :batch_number
                """), {"issue_number": material_issue.issue_number, "material_code": material_code,
                      "batch_number": batch_number})
                batch_remaining -= Decimal(str(returned or 0))

        available = max(Decimal("0"), min(batch_remaining, receipt_remaining))
        if payload.actual_consumed > available:
            raise HTTPException(status_code=409, detail={
                "message": "Consumption exceeds verified material available at Assembly",
                "available_quantity": float(available),
                "uom": uom,
            })

        event = AssemblyMaterialConsumptionEventModel(
            id=uuid.uuid4(),
            assembly_order_id=order.id,
            material_code=material_code,
            grn_batch_id=payload.grn_batch_id,
            grn_batch_qr_id=qr_row_id,
            component_putaway_id=payload.component_putaway_id,
            material_qr=material_qr,
            idempotency_key=idempotency_key,
            actual_consumed=payload.actual_consumed,
            uom=uom,
            consumed_at=datetime.now(),
            recorded_by=current_user.username,
        )
        uow.session.add(event)
        order.traceability_required = True
        try:
            await uow.session.flush()
            await uow.commit()
        except IntegrityError as exc:
            await uow.session.rollback()
            if "idempotency" in str(exc.orig).casefold() or "already been recorded" in str(exc.orig).casefold():
                raise HTTPException(status_code=409, detail="This consumption transaction has already been recorded") from exc
            raise HTTPException(status_code=409, detail="Database rejected the consumption transaction: verify the batch and available quantity") from exc

        remaining = available - payload.actual_consumed
        return _consumption_event_response(event, remaining)


class CompleteProductionPayload(BaseModel):
    produced_quantity: Decimal = Field(..., gt=0, description="Produced quantity must be greater than 0")
    notes: Optional[str] = None
    completed_steps: list[str] = Field(default_factory=list, description="Completed manufacturing step IDs or names")
    wastage_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    wastage_material_code: Optional[str] = None
    wastage_reason: Optional[str] = None


@router.post("/orders/{order_id}/complete-production")
async def complete_production(
    order_id: str,
    payload: CompleteProductionPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 3.3: Complete Production on an Assembly Order.
    Requires order to be in 'IN_PRODUCTION' status.
    Records actual produced quantity and completed_at in PostgreSQL.
    Transitions status to 'QC_PENDING' ready for Step 4: Quality Check.
    """
    if payload.produced_quantity <= Decimal("0"):
        raise HTTPException(status_code=400, detail="Produced quantity must be greater than 0.")

    async with uow:
        try:
            ord_uuid = uuid.UUID(order_id)
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.id == ord_uuid, AssemblyOrderModel.order_number == order_id)
            ), current_user)
        except ValueError:
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == order_id), current_user)

        res = await uow.session.execute(q)
        order = res.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail=f"Assembly Order '{order_id}' not found.")
        _require_assembly_unit(order, current_user)

        if order.status not in ("IN_PRODUCTION", "IN-PROGRESS", "RUNNING"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot complete production: Order '{order.order_number}' is in status '{order.status}', not 'IN_PRODUCTION'.",
            )

        verified_consumption_by_code: dict[str, Decimal] = {}
        if order.traceability_required:
            required_material_codes = {
                str(item.get("material_code") or "").strip().casefold()
                for item in _group_material_lines(order.items or [])
                if item.get("material_code")
            }
            verified_rows = (await uow.session.execute(
                select(
                    AssemblyMaterialConsumptionEventModel.material_code,
                    func.sum(AssemblyMaterialConsumptionEventModel.actual_consumed),
                )
                .outerjoin(
                    GrnBatchQrModel,
                    (GrnBatchQrModel.id == AssemblyMaterialConsumptionEventModel.grn_batch_qr_id)
                    & (GrnBatchQrModel.batch_id == AssemblyMaterialConsumptionEventModel.grn_batch_id)
                    & (GrnBatchQrModel.qr_code == AssemblyMaterialConsumptionEventModel.material_qr)
                    & (func.upper(func.trim(GrnBatchQrModel.item_code)) == func.upper(func.trim(AssemblyMaterialConsumptionEventModel.material_code))),
                )
                .outerjoin(PutawayMovementModel,
                           PutawayMovementModel.id == AssemblyMaterialConsumptionEventModel.component_putaway_id)
                .outerjoin(identities, and_(
                    identities.c.id == PutawayMovementModel.material_package_qr_id,
                    identities.c.kind == "CHILD",
                    identities.c.payload == AssemblyMaterialConsumptionEventModel.material_qr,
                    PutawayMovementModel.material_code == AssemblyMaterialConsumptionEventModel.material_code,
                ))
                .where(AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id,
                       or_(GrnBatchQrModel.id.is_not(None), identities.c.id.is_not(None)))
                .group_by(AssemblyMaterialConsumptionEventModel.material_code)
            )).all()
            verified_consumption_by_code = {
                str(code).strip().casefold(): Decimal(str(quantity))
                for code, quantity in verified_rows
            }
            missing_materials = sorted(
                code for code in required_material_codes
                if verified_consumption_by_code.get(code, Decimal("0")) <= 0
            )
            if missing_materials:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": "Verified actual consumption is required for every order material before production can complete",
                        "missing_material_codes": missing_materials,
                    },
                )

        required_steps = [step for step in (order.assembly_steps or []) if isinstance(step, dict) and step.get("required", True)]
        if required_steps:
            completed_keys = {str(value).strip().casefold() for value in payload.completed_steps}
            missing_steps = [
                str(step.get("name") or step.get("id") or "Unnamed step")
                for step in required_steps
                if str(step.get("id") or "").strip().casefold() not in completed_keys
                and str(step.get("name") or "").strip().casefold() not in completed_keys
                and str(step.get("status") or "").upper() != "COMPLETED"
            ]
            if missing_steps:
                raise HTTPException(status_code=400, detail="Complete all required manufacturing steps before finalizing production: " + ", ".join(missing_steps))
            updated_steps = []
            for step in (order.assembly_steps or []):
                step_copy = dict(step) if isinstance(step, dict) else {"name": str(step)}
                key_id = str(step_copy.get("id") or "").strip().casefold()
                key_name = str(step_copy.get("name") or "").strip().casefold()
                if key_id in completed_keys or key_name in completed_keys:
                    step_copy["status"] = "COMPLETED"
                updated_steps.append(step_copy)
            order.assembly_steps = updated_steps

        now = datetime.now()

        # Record production usage without deducting inventory again: stock was
        # already reduced by the warehouse Material Issue transaction.
        operator = current_user.username if current_user and current_user.username else "Assembly Operator"
        for item in (order.items or []):
            code = item.get("material_code") if isinstance(item, dict) else None
            if not code:
                continue
            actual = (
                verified_consumption_by_code.get(str(code).strip().casefold(), Decimal("0"))
                if order.traceability_required
                else Decimal(str(item.get("issued_quantity", item.get("required_quantity", 0)) or 0))
            )
            consumption = (await uow.session.execute(select(AssemblyMaterialConsumptionModel).where(
                AssemblyMaterialConsumptionModel.assembly_order_id == order.id,
                AssemblyMaterialConsumptionModel.material_code == code,
            ).with_for_update())).scalars().first()
            if consumption:
                consumption.assembled_quantity = payload.produced_quantity
                consumption.actual_consumed = actual
                consumption.recorded_by = operator
                consumption.recorded_at = now
            else:
                uow.session.add(AssemblyMaterialConsumptionModel(
                    id=uuid.uuid4(), assembly_order_id=order.id, material_code=code,
                    expected_per_unit=(actual / order.planned_quantity) if order.planned_quantity else actual,
                    assembled_quantity=payload.produced_quantity, actual_consumed=actual,
                    uom=item.get("uom", "PCS"), recorded_by=operator, recorded_at=now,
                ))
        if payload.wastage_quantity > 0:
            if not payload.wastage_material_code or not payload.wastage_reason:
                raise HTTPException(status_code=422, detail="Wastage material code and reason are required")
            uow.session.add(AssemblyScrapModel(
                id=uuid.uuid4(), assembly_order_id=order.id, material_code=payload.wastage_material_code,
                quantity=payload.wastage_quantity, uom=order.uom, reason=payload.wastage_reason,
                employee_team=operator,
            ))

        order.completed_quantity = payload.produced_quantity
        order.status = "QC_PENDING"  # Complete production transitions order to QC_PENDING for QC Inspector
        order.completed_at = now
        order.updated_at = now
        if payload.notes:
            order.notes = f"{order.notes or ''} [Production note: {payload.notes}]".strip()

        await uow.commit()

        logger.info(
            f"Assembly Order {order.order_number} completed production: {payload.produced_quantity} {order.uom} produced."
        )

        return {
            "status": "SUCCESS",
            "message": f"Production completed for Order {order.order_number}. Produced quantity recorded as {float(order.completed_quantity):g} {order.uom}. Order is ready for Quality Check.",
            "order_id": str(order.id),
            "order_number": order.order_number,
            "order_status": order.status,
            "target_quantity": float(order.planned_quantity),
            "produced_quantity": float(order.completed_quantity),
            "uom": order.uom,
            "completed_at": order.completed_at.isoformat(),
        }


# ==============================================================================
# STEP 4: FINAL QUALITY CHECK (QC)
# ==============================================================================

async def require_quality_inspector(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    allowed_roles = {"ASSEMBLY", "ASSEMBLY_MANAGER", "QUALITY", "QC", "ADMIN", "SUPERUSER"}
    if not user or not user.subject:
        raise HTTPException(status_code=401, detail="Authentication required for quality inspection.")
    if not (allowed_roles.intersection(role.upper() for role in user.roles) or
            {"quality:inspect", "assembly:quality:inspect"}.intersection(user.permissions)):
        raise HTTPException(status_code=403, detail="Not authorized to perform Assembly quality inspections.")
    return user


class AssemblyQcFinding(BaseModel):
    unit_number: int = Field(ge=1)
    component_id: str = Field(min_length=1, max_length=600)
    remark: str = Field(min_length=1, max_length=2000)
    photo: str = Field(max_length=2_000_000)

    @field_validator("remark")
    @classmethod
    def validate_remark(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a remark for each unchecked item.")
        return value.strip()

    @field_validator("photo")
    @classmethod
    def validate_photo(cls, value: str) -> str:
        prefix = "data:image/jpeg;base64,"
        if value.startswith(prefix):
            try:
                data = base64.b64decode(value[len(prefix):], validate=True)
                if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
                    return value
            except binascii.Error:
                pass
        raise ValueError("Capture a JPEG photo for each unchecked item.")


async def _assembly_qc_components(session, order: AssemblyOrderModel) -> list[dict]:
    items = order.items or []
    if not items and order.bom_id:
        bom = await session.scalars(
            select(BillOfMaterialsItemModel).where(BillOfMaterialsItemModel.bom_id == order.bom_id)
        )
        items = [
            {"material_code": row.material_code, "material_name": row.material_name}
            for row in bom
        ]
    codes = {str(item.get("material_code") or item.get("item_code") or "").strip().upper() for item in items} - {""}
    materials = {}
    if codes:
        rows = await session.scalars(select(MaterialModel).where(func.upper(MaterialModel.material_code).in_(codes)))
        materials = {material.material_code.upper(): material for material in rows}
    components = {}
    for item in items:
        code = str(item.get("material_code") or item.get("item_code") or "").strip().upper()
        if not code:
            continue
        material = materials.get(code)
        if material and material.sub_materials:
            for sub in material.sub_materials:
                name = sub if isinstance(sub, str) else sub["name"]
                sub_code = name if isinstance(sub, str) else sub.get("code") or name
                key = f"{code}/{sub_code}"
                components[key] = {"id": key, "code": sub_code, "name": name, "package": material.material_name}
        else:
            components[code] = {"id": code, "code": code, "name": item.get("material_name") or code}
    return list(components.values()) or [{"id": "finished-product", "code": order.product_code, "name": order.product_name}]


class QualityInspectionPayload(BaseModel):
    authorized_person_confirmed: bool = Field(..., strict=True)

    @field_validator("authorized_person_confirmed")
    @classmethod
    def validate_authorization_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm quality check was performed by an authorized person.")
        return value

    order_id: str
    passed_quantity: Decimal = Field(..., ge=0, description="Quantity that passed QC")
    failed_quantity: Decimal = Field(default=Decimal("0"), ge=0, description="Quantity that failed QC and is scrapped")
    rework_quantity: Decimal = Field(default=Decimal("0"), ge=0, description="Quantity that needs rework")
    held_quantity: Decimal = Field(default=Decimal("0"), ge=0, description="Quantity held pending disposition")
    notes: Optional[str] = None
    checklist_findings: list[AssemblyQcFinding] | None = None


@router.get("/quality/inspections/{order_id}/checklist")
async def get_quality_checklist(
    order_id: uuid.UUID,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    order = await uow.session.scalar(_scope_assembly_orders(
        select(AssemblyOrderModel).where(AssemblyOrderModel.id == order_id), current_user,
    ))
    if not order:
        raise HTTPException(404, "Assembly order not found")
    saved = await uow.session.scalar(
        select(AssemblyQualityInspectionModel.checklist).where(AssemblyQualityInspectionModel.assembly_order_id == order.id)
    )
    return saved if saved is not None else {"components": await _assembly_qc_components(uow.session, order), "findings": []}


@router.get("/quality/inspections")
async def list_quality_inspections(
    status: Optional[str] = Query(None, description="Filter: PENDING, PASSED, REWORK, FAILED, ALL"),
    search: Optional[str] = Query(None, description="Search by order number or product"),
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 4.1: List orders requiring Quality Inspection and past inspection records.
    Shows:
    - Order Number & ID
    - Product Code & Name
    - Produced Quantity
    - Passed / Failed / Rework Quantities
    - QC Status (PENDING_INSPECTION, PASSED, REWORK, FAILED)
    - Inspector & Inspected At
    - Notes
    """
    async with uow:
        # Fetch orders in QC_PENDING or that have an inspection
        orders_q = (
            select(AssemblyOrderModel, AssemblyQualityInspectionModel, AssemblyQualityInspectionModel.checklist.is_not(None))
            .options(defer(AssemblyQualityInspectionModel.checklist))
            .outerjoin(
                AssemblyQualityInspectionModel,
                AssemblyQualityInspectionModel.assembly_order_id == AssemblyOrderModel.id,
            )
            .where(
                or_(
                    AssemblyOrderModel.status.in_(["QC_PENDING", "COMPLETED", "REWORK_REQUIRED", "QC_FAILED"]),
                    AssemblyQualityInspectionModel.id.is_not(None),
                )
            )
            .order_by(AssemblyOrderModel.completed_at.desc().nullslast(), AssemblyOrderModel.created_at.desc())
        )
        orders_q = _scope_assembly_orders(orders_q, current_user)

        res = await uow.session.execute(orders_q)
        rows = res.all()

        source_codes = await _order_source_material_codes(uow.session, {order.id: order for order, _, _ in rows}.values())
        results = []
        for order, inspection, has_checklist in rows:
            # Determine effective QC status
            if inspection:
                qc_st = inspection.status
                passed_qty = float(inspection.passed_quantity)
                failed_qty = float(inspection.failed_quantity)
                rework_qty = float(inspection.rework_quantity)
                held_qty = float(inspection.held_quantity)
                inspected_at = inspection.inspected_at.isoformat() if inspection.inspected_at else None
                qc_notes = inspection.notes
            else:
                qc_st = "PENDING_INSPECTION"
                passed_qty = 0.0
                failed_qty = 0.0
                rework_qty = 0.0
                held_qty = 0.0
                inspected_at = None
                qc_notes = None

            qc_group = _qc_status_group(qc_st, rework_qty, held_qty)
            # Filter by search
            if search:
                sterm = search.strip().lower()
                matches = (
                    sterm in order.order_number.lower()
                    or (order.product_name and sterm in order.product_name.lower())
                    or (order.product_code and sterm in order.product_code.lower())
                )
                if not matches and not _matches_source_material_code(sterm, source_codes.get(order.id, [])):
                    continue

            # Filter by status
            if status and status.upper() != "ALL":
                st_filter = _qc_status_group(status.strip())
                if qc_group != st_filter and qc_st.upper() != status.strip().upper():
                    continue

            results.append({
                "order_id": str(order.id),
                "order_number": order.order_number,
                "assembly_unit_code": order.assembly_unit_code,
                "product_code": order.product_code or "",
                "source_package_codes": source_codes.get(order.id, []),
                "product_name": order.product_name,
                "uom": order.uom or "PCS",
                "produced_quantity": float(order.completed_quantity),
                "target_quantity": float(order.planned_quantity),
                "passed_quantity": passed_qty,
                "failed_quantity": failed_qty,
                "rework_quantity": rework_qty,
                "held_quantity": held_qty,
                "qc_status": qc_st,
                "qc_status_group": qc_group,
                "order_status": order.status,
                "inspected_at": inspected_at,
                "notes": qc_notes,
                "has_checklist": has_checklist,
                "can_inspect": order.status in ("QC_PENDING", "REWORK_REQUIRED") or (inspection is None and order.status == "QC_PENDING"),
                "completed_at": order.completed_at.isoformat() if order.completed_at else None,
            })

        return results


@router.post("/quality/inspect")
async def perform_quality_inspection(
    payload: QualityInspectionPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(require_quality_inspector),
):
    """
    Step 4.2 & 5.1: Perform final Quality Check.
    1. Validates quantities against produced quantity.
    2. Records QC inspection in assembly_quality_inspection.
    3. Updates assembly_order status:
       - If all passed -> COMPLETED
       - If rework > 0 -> REWORK_REQUIRED
       - If failed > 0 and passed == 0 -> QC_FAILED
    4. Automatically creates Finished Goods record for QC-passed items (Step 8 & 9):
       - Generates unique Finished Good QR code
       - Physical location remains inside Assembly (location_code: ASSEMBLY-STORAGE-01)
       - Status set to AVAILABLE
    """
    async with uow:
        await require_section_schema(uow.session)
        try:
            ord_uuid = uuid.UUID(payload.order_id)
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(
                or_(AssemblyOrderModel.id == ord_uuid, AssemblyOrderModel.order_number == payload.order_id)
            ), current_user)
        except ValueError:
            q = _scope_assembly_orders(select(AssemblyOrderModel).where(AssemblyOrderModel.order_number == payload.order_id), current_user)

        res = await uow.session.execute(q.with_for_update())
        order = res.scalars().first()
        if not order:
            raise HTTPException(status_code=404, detail=f"Assembly Order '{payload.order_id}' not found.")
        _require_assembly_unit(order, current_user)

        # Require order to be in QC_PENDING or REWORK_REQUIRED
        if order.status not in ("QC_PENDING", "REWORK_REQUIRED", "IN_PRODUCTION"):
            # Check if already inspected
            ins_res = await uow.session.execute(
                select(AssemblyQualityInspectionModel).where(
                    AssemblyQualityInspectionModel.assembly_order_id == order.id
                )
            )
            existing_ins = ins_res.scalars().first()
            if existing_ins and existing_ins.status == "PASSED":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Order '{order.order_number}' already passed QC on {existing_ins.inspected_at.isoformat()}.",
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Order '{order.order_number}' is in status '{order.status}'. Only orders awaiting QC ('QC_PENDING') can be inspected.",
            )

        # Validate total inspected quantity matches produced quantity
        total_inspected = payload.passed_quantity + payload.failed_quantity + payload.rework_quantity + payload.held_quantity
        if total_inspected != order.completed_quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Total inspected quantity ({total_inspected:g} {order.uom}) must match "
                    f"the produced quantity ({order.completed_quantity:g} {order.uom}). "
                    f"[Accepted: {payload.passed_quantity:g}, Rejected: {payload.failed_quantity:g}, Rework: {payload.rework_quantity:g}, Held: {payload.held_quantity:g}]"
                ),
            )

        checklist = None
        failed_units = set()
        if payload.checklist_findings is not None:
            if order.completed_quantity != order.completed_quantity.to_integral_value():
                raise HTTPException(422, "A unit checklist requires a whole produced quantity.")
            components = await _assembly_qc_components(uow.session, order)
            component_ids = {item["id"] for item in components}
            entries = payload.checklist_findings
            if sum(len(entry.photo) for entry in entries) > 12_000_000:
                raise HTTPException(422, "Checklist photos exceed the 12 MB submission limit.")
            keys = {(entry.unit_number, entry.component_id) for entry in entries}
            if len(keys) != len(entries) or any(
                number > order.completed_quantity or component not in component_ids for number, component in keys
            ):
                raise HTTPException(422, "Checklist contains duplicate or unknown unit components.")
            failed_units = {number for number, _ in keys}
            if len(failed_units) != payload.failed_quantity or payload.rework_quantity or payload.held_quantity:
                raise HTTPException(422, "Failed quantity must match the units with unchecked items.")
            checklist = {"components": components, "findings": [entry.model_dump() for entry in entries]}

        now = datetime.now(timezone.utc).replace(tzinfo=None)

        # Determine QC outcome status
        if payload.passed_quantity == order.completed_quantity:
            qc_status = "QC_APPROVED"
            order.status = "COMPLETED"
        else:
            qc_status = "PARTIALLY_APPROVED" if payload.passed_quantity > Decimal("0") else "REJECTED"
            order.status = "REWORK_REQUIRED" if payload.rework_quantity > Decimal("0") else "QC_FAILED"

        order.rejected_quantity = payload.failed_quantity + payload.rework_quantity
        order.updated_at = now

        # Upsert AssemblyQualityInspectionModel
        ins_res = await uow.session.execute(
            select(AssemblyQualityInspectionModel).where(
                AssemblyQualityInspectionModel.assembly_order_id == order.id
            )
        )
        inspection = ins_res.scalars().first()
        previous_passed = inspection.passed_quantity if inspection else Decimal("0")
        if not inspection:
            inspection = AssemblyQualityInspectionModel(
                assembly_order_id=order.id,
                produced_quantity=order.completed_quantity,
                passed_quantity=payload.passed_quantity,
                failed_quantity=payload.failed_quantity,
                rework_quantity=payload.rework_quantity,
                held_quantity=payload.held_quantity,
                status=qc_status,
                inspected_by=current_user.username,
                inspected_by_user_id=current_user.subject,
                authorized_person_confirmed=payload.authorized_person_confirmed,
                notes=payload.notes,
                checklist=checklist,
                inspected_at=now,
                created_at=now,
                updated_at=now,
            )
            uow.session.add(inspection)
        else:
            inspection.produced_quantity = order.completed_quantity
            inspection.passed_quantity = payload.passed_quantity
            inspection.failed_quantity = payload.failed_quantity
            inspection.rework_quantity = payload.rework_quantity
            inspection.held_quantity = payload.held_quantity
            inspection.status = qc_status
            inspection.inspected_by = current_user.username
            inspection.inspected_by_user_id = current_user.subject
            inspection.authorized_person_confirmed = payload.authorized_person_confirmed
            inspection.notes = payload.notes
            inspection.checklist = checklist
            inspection.inspected_at = now
            inspection.updated_at = now

        fg_created = None
        # Step 8 & 9: Only QC-passed products become Finished Goods with unique QR
        if payload.passed_quantity > Decimal("0") or previous_passed > Decimal("0"):
            if payload.passed_quantity != payload.passed_quantity.to_integral_value():
                raise HTTPException(422, "Passed finished-goods quantity must be a whole number for unit serialization.")
            existing_fgs = (await uow.session.execute(
                select(AssemblyFinishedGoodsModel).where(
                    AssemblyFinishedGoodsModel.assembly_order_id == order.id
                ).with_for_update()
            )).scalars().all()
            if existing_fgs and payload.passed_quantity != previous_passed:
                raise HTTPException(409, "Serialized finished goods already exist; QC quantity adjustments require unit-level reversal.")

            created_units = []
            if not existing_fgs:
              unit_numbers = (
                  (number for number in range(1, int(order.completed_quantity) + 1) if number not in failed_units)
                  if checklist is not None else range(1, int(payload.passed_quantity) + 1)
              )
              for unit_number in unit_numbers:
                unique_token = uuid.uuid4().hex[:8].upper()
                batch_number = f"FG-UNIT-{now.strftime('%Y%m%d')}-{unique_token}"
                serial_str = f"SN-{order.product_code or 'FG'}-{order.order_number}-U{unit_number:04d}-{unique_token}"
                qr_payload_str = (
                    f"FG|CODE:{order.product_code}|NAME:{order.product_name}|ORDER:{order.order_number}|"
                    f"BATCH:{batch_number}|SERIAL:{serial_str}|UNIT:{unit_number}|QTY:1|QC:QC_APPROVED|LOC:ASSEMBLY-STORAGE-01"
                )
                fg = AssemblyFinishedGoodsModel(
                    assembly_order_id=order.id,
                    product_code=order.product_code or "UNKNOWN",
                    product_name=order.product_name,
                    quantity=Decimal("1"),
                    uom=order.uom or "PCS",
                    status="QC_APPROVED",
                    warehouse_id="ASSEMBLY",
                    location_code="ASSEMBLY-STORAGE-01",
                    on_hand_before=Decimal("0"),
                    on_hand_after=Decimal("1"),
                    qr_code=qr_payload_str,
                    serial_number=serial_str,
                    batch_number=batch_number,
                    posted_at=now,
                    updated_at=now,
                )
                uow.session.add(fg)
                await uow.session.flush()
                await assign_section_main_id(uow.session, fg)
                await generate_sections(uow.session, fg)
                created_units.append(fg)
            else:
                created_units = existing_fgs

            serialized_units = [{
                    "fg_id": str(fg.id), "unit_number": index, "product_code": fg.product_code,
                    "product_name": fg.product_name, "quantity": 1.0, "uom": fg.uom,
                    "status": fg.status, "location_code": fg.location_code, "qr_code": fg.qr_code,
                    **(await section_summary(uow.session, fg.id)), "serial_number": fg.serial_number,
                    "batch_number": fg.batch_number,
                } for index, fg in enumerate(created_units, start=1)]
            fg_created = {
                "unit_count": len(serialized_units),
                "section_count": sum(len(unit["sections"]) for unit in serialized_units),
                "units": serialized_units,
            }

        await uow.commit()

        logger.info(
            f"Quality Inspection for Order {order.order_number}: {qc_status} "
            f"(Accepted: {payload.passed_quantity}, Rejected: {payload.failed_quantity}, Rework: {payload.rework_quantity}, Held: {payload.held_quantity})"
        )

        return {
            "status": "SUCCESS",
            "message": f"Quality inspection completed for Order {order.order_number}. Result: {qc_status}.",
            "order_number": order.order_number,
            "order_status": order.status,
            "qc_status": qc_status,
            "produced_quantity": float(order.completed_quantity),
            "passed_quantity": float(payload.passed_quantity),
            "failed_quantity": float(payload.failed_quantity),
            "rework_quantity": float(payload.rework_quantity),
            "held_quantity": float(payload.held_quantity),
            "authorized_person_confirmed": payload.authorized_person_confirmed,
            "inspected_at": now.isoformat(),
            "finished_goods": fg_created,
        }


# ==============================================================================
# STEP 5: FINISHED GOODS TRACKING & QR GENERATION INSIDE ASSEMBLY
# ==============================================================================

@router.post("/dispatch/{dispatch_id}/allocate-fifo")
async def allocate_finished_goods_fifo(
    dispatch_id: str,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """Allocate persisted QC-approved Assembly FG batches oldest-first."""
    try:
        dispatch_uuid = uuid.UUID(dispatch_id)
    except ValueError:
        dispatch_uuid = (await uow.session.execute(select(DispatchModel.id).where(DispatchModel.dispatch_number == dispatch_id))).scalar_one_or_none()
    if not dispatch_uuid:
        raise HTTPException(404, "Dispatch order not found")
    dispatch = await uow.session.get(DispatchModel, dispatch_uuid)
    if not dispatch:
        raise HTTPException(404, "Dispatch order not found")
    unit_scope = _assembly_unit_scope(current_user)
    allocation_unit = dispatch.assembly_unit_code
    if isinstance(unit_scope, set):
        if not allocation_unit or allocation_unit.upper() not in unit_scope:
            raise HTTPException(404, "Dispatch order not found")
        allocation_unit = allocation_unit.upper()
    elif isinstance(unit_scope, str):
        if not unit_scope or allocation_unit and allocation_unit.upper() != unit_scope:
            raise HTTPException(404, "Dispatch order not found")
        allocation_unit = unit_scope
    try:
        result = await allocate_fifo(uow.session, dispatch_uuid, assembly_unit_code=allocation_unit)
        await uow.session.commit()
    except HTTPException:
        await uow.session.rollback()
        raise
    return {"dispatch_id": str(dispatch_uuid), "allocated": result, "status": "ALLOCATED"}

async def _order_source_material_codes(session, orders):
    children_by_order = {
        order.id: {item["material_code"].strip() for item in order.items or []
                   if isinstance(item, dict) and isinstance(item.get("material_code"), str) and item["material_code"].strip()}
        for order in orders
    }
    codes = set().union(*children_by_order.values())
    if not codes:
        return {}
    rows = (await session.execute(
        select(identities.c.payload, MaterialModel.material_code)
        .join(MaterialModel, MaterialModel.id == identities.c.material_id)
        .where(identities.c.kind == "CHILD", identities.c.payload.in_(codes))
    )).all()
    parent_by_child = dict(rows)
    return {
        order_id: sorted({parent_by_child[code] for code in children if code in parent_by_child})
        for order_id, children in children_by_order.items()
    }


def _matches_source_material_code(search: str, codes: list[str]) -> bool:
    display_search = display_material_code(search).casefold()
    return any(search in code.casefold() or display_search in display_material_code(code).casefold() for code in codes)


@router.get("/finished-goods")
async def list_assembly_finished_goods(
    search: Optional[str] = Query(None, description="Search by product, order # or QR"),
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
    group_by: Optional[str] = None,
):
    """
    Step 5.1: List Finished Goods records stored physically inside Assembly.
    Reads from PostgreSQL assembly_finished_goods joined with assembly_order.
    Shows:
    - FG ID
    - Order Number
    - Product Code & Name
    - Quantity & UOM
    - Status (AVAILABLE)
    - Storage Location (ASSEMBLY-STORAGE-01)
    - QR Code string
    - Serial Number
    - Date Posted
    """
    async with uow:
        q = (
            select(AssemblyFinishedGoodsModel, AssemblyOrderModel)
            .join(AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id)
            .order_by(AssemblyFinishedGoodsModel.posted_at.desc())
        )
        q = _scope_assembly_orders(q, current_user)

        res = await uow.session.execute(await compatible_fg_read(uow.session, q))
        rows = res.all()
        source_packages = await _order_source_material_codes(uow.session, {order.id: order for _, order in rows}.values())

        results = []
        for fg, order in rows:
            if search and group_by != "product":
                sterm = search.strip().lower()
                matches = (
                    sterm in order.order_number.lower()
                    or (fg.product_name and sterm in fg.product_name.lower())
                    or (fg.product_code and sterm in fg.product_code.lower())
                    or (fg.serial_number and sterm in fg.serial_number.lower())
                    or (fg.qr_code and sterm in fg.qr_code.lower())
                    or _matches_source_material_code(sterm, source_packages.get(order.id, []))
                )
                if not matches:
                    continue

            qc = (await uow.session.execute(select(AssemblyQualityInspectionModel).where(AssemblyQualityInspectionModel.assembly_order_id == order.id))).scalar_one_or_none()
            quantities = await stock_quantities(uow.session, fg)
            results.append({
                **quantities,
                "qc_approved_quantity": quantities["produced_quantity"],
                # Each row is one serialized physical unit. Product grouping
                # sums these rows, so using the order total here would multiply
                # the produced count by the number of serialized units.
                "produced_quantity": float(fg.quantity),
                "manufacturing_date": (order.completed_at or fg.posted_at).isoformat(),
                "qc_status": qc.status if qc else fg.status,
                "inspected_by": qc.inspected_by if qc else None,
                "inspected_at": qc.inspected_at.isoformat() if qc and qc.inspected_at else None,
                "batch_number": fg.batch_number,
                "id": str(fg.id),
                "order_id": str(order.id),
                "order_number": order.order_number,
                "assembly_unit_code": order.assembly_unit_code,
                "source_package_codes": source_packages.get(order.id, []),
                "product_code": fg.product_code,
                "product_name": fg.product_name,
                "quantity": float(fg.quantity),
                "uom": fg.uom,
                "status": fg.status,
                "warehouse_id": fg.warehouse_id,
                "location_code": fg.location_code,
                "qr_code": fg.qr_code,
                **(await section_summary(uow.session, fg.id)),
                "serial_number": fg.serial_number,
                "posted_at": fg.posted_at.isoformat() if fg.posted_at else None,
            })

        if group_by == "product":
            products = {}
            for batch in results:
                key = (batch["product_code"], batch["uom"])
                if key not in products:
                    products[key] = {**batch, "batches": [], **{name: Decimal("0") for name in (
                        "produced_quantity", "available_quantity", "reserved_quantity", "dispatched_quantity", "qc_approved_quantity", "quantity")}}
                product = products[key]
                product["batches"].append(batch)
                for name in ("produced_quantity", "available_quantity", "reserved_quantity", "dispatched_quantity", "qc_approved_quantity", "quantity"):
                    product[name] += Decimal(str(batch[name]))
            results = list(products.values())
            for product in results:
                product["source_package_codes"] = sorted({
                    code for batch in product["batches"] for code in batch["source_package_codes"]
                })
                product["status"] = "AVAILABLE" if product["available_quantity"] > 0 else "OUT_OF_STOCK"
                product["allocation_enabled"] = product["available_quantity"] > 0
                product["batches"].sort(key=lambda batch: (batch["posted_at"] or "", batch["id"]))
            if search:
                term = search.strip().casefold()
                results = [
                    product for product in results
                    if _matches_source_material_code(term, product["source_package_codes"]) or any(
                        term in str(batch.get(field) or "").casefold()
                        for batch in product["batches"]
                        for field in ("product_code", "product_name", "order_number", "batch_number", "serial_number", "qr_code", "location_code")
                    )
                ]
        return results


@router.get("/finished-goods/inventory-summary")
async def get_finished_goods_inventory_summary(
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """Return Assembly-resident FG inventory without treating it as a warehouse."""
    async with uow:
        unit_code = _assembly_unit_scope(current_user)
        if unit_code is not None:
            if isinstance(unit_code, set):
                order_ids = select(AssemblyOrderModel.id).where(AssemblyOrderModel.assembly_unit_code.in_(unit_code)) if unit_code else select(AssemblyOrderModel.id).where(AssemblyOrderModel.id.is_(None))
            else:
                order_ids = select(AssemblyOrderModel.id).where(AssemblyOrderModel.assembly_unit_code == unit_code) if unit_code else select(AssemblyOrderModel.id).where(AssemblyOrderModel.id.is_(None))
            produced = (await uow.session.execute(select(func.coalesce(func.sum(AssemblyOrderModel.completed_quantity), 0)).where(AssemblyOrderModel.id.in_(order_ids), AssemblyOrderModel.completed_quantity > 0))).scalar_one()
            inspection_query = select(AssemblyQualityInspectionModel).where(AssemblyQualityInspectionModel.assembly_order_id.in_(order_ids))
            fg_query = select(AssemblyFinishedGoodsModel).where(AssemblyFinishedGoodsModel.assembly_order_id.in_(order_ids))
        else:
            produced = (await uow.session.execute(select(func.coalesce(func.sum(AssemblyOrderModel.completed_quantity), 0)).where(AssemblyOrderModel.completed_quantity > 0))).scalar_one()
            inspection_query = select(AssemblyQualityInspectionModel)
            fg_query = select(AssemblyFinishedGoodsModel)
        inspected = (await uow.session.execute(inspection_query)).scalars().all()
        finished_goods = (await uow.session.execute(await compatible_fg_read(uow.session, fg_query))).scalars().all()
        totals = [await stock_quantities(uow.session, fg) for fg in finished_goods]
        reserved = sum(t["reserved_quantity"] for t in totals)
        dispatched = sum(t["dispatched_quantity"] for t in totals)
        approved = sum(t["produced_quantity"] for t in totals)
        available = sum(t["available_quantity"] for t in totals)
        rejected_held = sum((i.failed_quantity + i.rework_quantity + i.held_quantity for i in inspected), Decimal("0"))
        packed_query = (
            select(DispatchItemModel.quantity_packed, func.sum(AssemblyFinishedGoodsAllocationModel.quantity))
            .join(AssemblyFinishedGoodsAllocationModel, AssemblyFinishedGoodsAllocationModel.dispatch_item_id == DispatchItemModel.id)
            .where(AssemblyFinishedGoodsAllocationModel.status.in_(["ALLOCATED", "LOADED"]))
            .group_by(DispatchItemModel.id, DispatchItemModel.quantity_packed)
        )
        if unit_code is not None:
            packed_query = packed_query.where(AssemblyFinishedGoodsAllocationModel.finished_goods_id.in_(select(AssemblyFinishedGoodsModel.id).where(AssemblyFinishedGoodsModel.assembly_order_id.in_(order_ids))))
        packed_rows = (await uow.session.execute(packed_query)).all()
        packed = sum((min(packed_qty or Decimal("0"), allocated_qty) for packed_qty, allocated_qty in packed_rows), Decimal("0"))
        fifo_dates = sorted((fg.posted_at for fg in finished_goods if fg.posted_at), key=lambda d: d)
        return {
            "total_produced": float(produced),
            "qc_approved": float(approved),
            "available": float(available),
            "reserved": float(reserved),
            "packed": float(packed),
            "dispatched": float(dispatched),
            "rejected_held": float(rejected_held),
            "fifo_oldest_completion": fifo_dates[0].isoformat() if fifo_dates else None,
            "assembly_location": "ASSEMBLY-STORAGE-01",
        }


@router.get("/finished-goods/{fg_id}")
async def get_assembly_finished_goods_detail(
    fg_id: str,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    """
    Step 5.2: Get Finished Goods detail and printable label data.
    """
    async with uow:
        try:
            fg_uuid = uuid.UUID(fg_id)
            q = (
                select(AssemblyFinishedGoodsModel, AssemblyOrderModel)
                .join(AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id)
                .where(AssemblyFinishedGoodsModel.id == fg_uuid)
            )
        except ValueError:
            q = (
                select(AssemblyFinishedGoodsModel, AssemblyOrderModel)
                .join(AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id)
                .where(
                    or_(
                        AssemblyFinishedGoodsModel.serial_number == fg_id,
                        AssemblyOrderModel.order_number == fg_id,
                    )
                )
            )

        q = _scope_assembly_orders(q, current_user)

        res = await uow.session.execute(await compatible_fg_read(uow.session, q))
        row = res.first()
        if not row:
            raise HTTPException(status_code=404, detail=f"Finished goods record '{fg_id}' not found.")

        fg, order = row
        qc = (await uow.session.execute(select(AssemblyQualityInspectionModel).where(AssemblyQualityInspectionModel.assembly_order_id == order.id))).scalar_one_or_none()
        quantities = await stock_quantities(uow.session, fg)
        return {
            **quantities,
            "qc_approved_quantity": quantities["produced_quantity"],
            "produced_quantity": float(order.completed_quantity),
            "manufacturing_date": (order.completed_at or fg.posted_at).isoformat(),
            "qc_status": qc.status if qc else fg.status,
            "inspected_by": qc.inspected_by if qc else None,
            "inspected_at": qc.inspected_at.isoformat() if qc and qc.inspected_at else None,
            "id": str(fg.id),
            "order_id": str(order.id),
            "order_number": order.order_number,
            "product_code": fg.product_code,
            "product_name": fg.product_name,
            "quantity": float(fg.quantity),
            "uom": fg.uom,
            "status": fg.status,
            "warehouse_id": fg.warehouse_id,
            "location_code": fg.location_code,
            "qr_code": fg.qr_code,
            **(await section_summary(uow.session, fg.id)),
            "serial_number": fg.serial_number,
            "batch_number": fg.batch_number,
            "posted_at": fg.posted_at.isoformat() if fg.posted_at else None,
            "label_payload": {
                "title": "FINISHED GOODS ACCEPTANCE LABEL",
                "product_name": fg.product_name,
                "product_code": fg.product_code,
                "order_number": order.order_number,
                "quantity": f"{float(fg.quantity):g} {fg.uom}",
                "serial_number": fg.serial_number,
                "batch_number": fg.batch_number,
                "qr_code": fg.qr_code,
            **(await section_summary(uow.session, fg.id)),
                "location": fg.location_code,
                "inspected_by": qc.inspected_by if qc else "QC Certified",
                "date": fg.posted_at.strftime("%Y-%m-%d %H:%M") if fg.posted_at else None,
                "qc_status": fg.status,
            },
        }


def _parse_finished_goods_qr_identity(value: str) -> dict[str, str]:
    """Parse the existing FG|KEY:value payload without creating a new identity."""
    if not value.startswith("FG|"):
        raise ValueError("not an FG payload")
    fields: dict[str, str] = {}
    for part in value.split("|")[1:]:
        key, separator, field_value = part.partition(":")
        key = key.strip().upper()
        if not separator or not key or not field_value.strip():
            raise HTTPException(status_code=400, detail="Malformed finished-goods QR identity")
        if key in {"CODE", "ORDER", "BATCH"} and key in fields:
            raise HTTPException(status_code=400, detail="Ambiguous finished-goods QR identity")
        fields[key] = field_value.strip()
    if not all(fields.get(key) for key in ("CODE", "ORDER", "BATCH")):
        raise HTTPException(status_code=400, detail="Malformed finished-goods QR identity")
    return fields


@router.get("/finished-goods/{fg_id:path}/traceability")
async def get_finished_goods_traceability(
    fg_id: str = Path(..., min_length=1, max_length=512),
    uow: UnitOfWork = Depends(get_uow),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Read-only backward traceability for one persisted finished-goods batch."""
    allowed_roles = {"ASSEMBLY", "ASSEMBLY_MANAGER", "QUALITY", "QC", "ADMIN", "SUPERUSER"}
    if not current_user or not current_user.subject:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not (allowed_roles.intersection(role.upper() for role in (current_user.roles or [])) or
            {"quality:inspect", "assembly:quality:inspect", "assembly:traceability:read"}.intersection(current_user.permissions or [])):
        raise HTTPException(status_code=403, detail="Not authorized to view Assembly finished-goods traceability")

    async with uow:
        fg_order_query = select(AssemblyFinishedGoodsModel, AssemblyOrderModel).join(
            AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id
        )
        fg_order_query = _scope_assembly_orders(fg_order_query, current_user)
        fg_order_query = await compatible_fg_read(uow.session, fg_order_query)
        fg = order = None
        try:
            fg_uuid = uuid.UUID(fg_id)
            resolved = (await uow.session.execute(fg_order_query.where(AssemblyFinishedGoodsModel.id == fg_uuid))).all()
        except ValueError:
            resolved = (await uow.session.execute(fg_order_query.where(or_(
                AssemblyFinishedGoodsModel.qr_code == fg_id,
                AssemblyFinishedGoodsModel.serial_number == fg_id,
                AssemblyFinishedGoodsModel.batch_number == fg_id,
            )).limit(5))).all()
            if not resolved and fg_id.startswith("FG|"):
                identity = _parse_finished_goods_qr_identity(fg_id)
                resolved = (await uow.session.execute(fg_order_query.where(
                    AssemblyFinishedGoodsModel.batch_number == identity["BATCH"],
                    AssemblyFinishedGoodsModel.product_code == identity["CODE"],
                    AssemblyOrderModel.order_number == identity["ORDER"],
                ).limit(5))).all()
        distinct = {str(row[0].id): row for row in resolved}
        if len(distinct) > 1:
            raise HTTPException(status_code=409, detail="Finished-goods identity matches multiple records")
        if not distinct:
            raise HTTPException(status_code=404, detail="Finished-goods record not found")
        fg, order = next(iter(distinct.values()))

        # Material consumption is recorded at work-order level and is shared by
        # every individually serialized finished unit produced by that order.
        fg_count = await uow.session.scalar(select(func.count(AssemblyFinishedGoodsModel.id)).where(
            AssemblyFinishedGoodsModel.assembly_order_id == order.id
        )) or 0
        qc = await uow.session.scalar(select(AssemblyQualityInspectionModel).where(
            AssemblyQualityInspectionModel.assembly_order_id == order.id
        ))

        event_rows = (await uow.session.execute(
            select(
                AssemblyMaterialConsumptionEventModel,
                func.coalesce(GrnBatchQrModel.qr_code, identities.c.payload),
                func.coalesce(GrnBatchQrModel.qr_payload, identities.c.payload),
                func.coalesce(GrnBatchQrModel.item_code, PutawayMovementModel.material_code),
                func.coalesce(GrnBatchModel.batch_number, PutawayMovementModel.batch_lot),
                func.coalesce(GrnLineModel.item_code, PutawayMovementModel.material_code),
                func.coalesce(GrnLineModel.material_name, identities.c.name),
                func.coalesce(GrnLineModel.uom, PutawayMovementModel.uom),
                GrnModel.grn_number,
                GrnModel.id,
                GrnModel.supplier_name,
                GrnModel.supplier_company_name,
                MaterialModel.material_code,
                func.coalesce(GrnModel.asn_number, AsnModel.asn_number),
                PutawayMovementModel.destination_location,
                PutawayMovementModel.confirmed_at,
            )
            .select_from(AssemblyMaterialConsumptionEventModel)
            .outerjoin(GrnBatchQrModel, and_(
                GrnBatchQrModel.id == AssemblyMaterialConsumptionEventModel.grn_batch_qr_id,
                GrnBatchQrModel.batch_id == AssemblyMaterialConsumptionEventModel.grn_batch_id,
                GrnBatchQrModel.qr_code == AssemblyMaterialConsumptionEventModel.material_qr,
            ))
            .outerjoin(GrnBatchModel, GrnBatchModel.id == AssemblyMaterialConsumptionEventModel.grn_batch_id)
            .outerjoin(GrnLineModel, GrnLineModel.id == GrnBatchModel.grn_line_id)
            .outerjoin(PutawayMovementModel, PutawayMovementModel.id == AssemblyMaterialConsumptionEventModel.component_putaway_id)
            .outerjoin(identities, and_(
                identities.c.id == PutawayMovementModel.material_package_qr_id, identities.c.kind == "CHILD",
                identities.c.payload == AssemblyMaterialConsumptionEventModel.material_qr,
            ))
            .outerjoin(MaterialModel, MaterialModel.id == identities.c.material_id)
            .outerjoin(PutawayTaskModel, PutawayTaskModel.id == PutawayMovementModel.putaway_task_id)
            .outerjoin(GrnModel, GrnModel.id == func.coalesce(GrnLineModel.grn_id, PutawayTaskModel.grn_id))
            .outerjoin(AsnModel, AsnModel.id == GrnModel.asn_id)
            .where(AssemblyMaterialConsumptionEventModel.assembly_order_id == order.id)
            .order_by(AssemblyMaterialConsumptionEventModel.consumed_at, AssemblyMaterialConsumptionEventModel.id)
        )).all()
        legacy_rows = (await uow.session.execute(select(AssemblyMaterialConsumptionModel).where(
            AssemblyMaterialConsumptionModel.assembly_order_id == order.id
        ))).scalars().all()

        valid_events: list[dict[str, Any]] = []
        unlinked_records: list[dict[str, Any]] = []
        grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
        verified_by_material: dict[str, Decimal] = {}
        all_material_batch_keys: set[tuple[str, str]] = set()
        for row in event_rows:
            (event, qr_code, qr_payload, qr_item_code, batch_number, line_code, material_name, line_uom,
             grn_number, grn_id, supplier_name, supplier_company_name, package_code,
             asn_number, putaway_location, putaway_at) = row
            lot_key = str(event.grn_batch_id or event.component_putaway_id)
            all_material_batch_keys.add((event.material_code.strip().upper(), lot_key))
            is_verified = bool(
                qr_code and qr_payload and str(qr_payload).strip()
                and event.material_qr == qr_code
                and qr_item_code and qr_item_code.strip().casefold() == event.material_code.strip().casefold()
                and batch_number and line_code
                and line_code.strip().casefold() == event.material_code.strip().casefold()
            )
            event_data = {
                "consumption_event_id": str(event.id), "material_code": event.material_code,
                "grn_batch_id": str(event.grn_batch_id) if event.grn_batch_id else None,
                "component_putaway_id": str(event.component_putaway_id) if event.component_putaway_id else None,
                "batch_number": batch_number,
                "original_material_qr_reference": event.material_qr,
                "quantity_consumed": float(event.actual_consumed), "uom": event.uom,
                "consumed_at": event.consumed_at.isoformat(), "recorded_by": event.recorded_by,
                "traceability_status": "VERIFIED" if is_verified else "UNLINKED",
            }
            if not is_verified:
                unlinked_records.append({**event_data, "reason": "Original GRN batch, QR identity, or stored QR payload is missing or inconsistent."})
                continue
            valid_events.append(event_data)
            material_key = event.material_code.strip().upper()
            verified_by_material[material_key] = verified_by_material.get(material_key, Decimal("0")) + Decimal(str(event.actual_consumed))
            group_key = (material_key, lot_key, qr_code)
            if group_key not in grouped:
                grouped[group_key] = {
                    "material_code": event.material_code, "material_name": material_name or event.material_code,
                    "grn_batch_id": str(event.grn_batch_id) if event.grn_batch_id else None,
                    "component_putaway_id": str(event.component_putaway_id) if event.component_putaway_id else None,
                    "batch_number": batch_number,
                    "original_qr_identity": qr_code, "original_qr_payload": qr_payload,
                    "quantity_consumed": Decimal("0"), "uom": event.uom,
                    "grn_reference": {"grn_id": str(grn_id) if grn_id else None,
                                      "grn_number": grn_number},
                    "supplier": {"supplier_name": supplier_company_name or supplier_name,
                                 "source": "GRN supplier snapshot" if (supplier_company_name or supplier_name) else None},
                    "consumption_event_ids": [],
                    "genealogy": {
                        "source_package_code": package_code,
                        "asn_number": asn_number,
                        "putaway_location": putaway_location,
                        "putaway_at": putaway_at.isoformat() if putaway_at else None,
                    },
                }
            group = grouped[group_key]
            group["quantity_consumed"] += Decimal(str(event.actual_consumed))
            group["consumption_event_ids"].append(str(event.id))

        # Legacy aggregate rows are considered unlinked only when they are not
        # represented by verified event totals (Phase 2A mirrors those totals).
        for legacy in legacy_rows:
            code = legacy.material_code.strip().upper()
            amount = Decimal(str(legacy.actual_consumed))
            event_amount = verified_by_material.get(code, Decimal("0"))
            if event_amount < amount:
                unlinked_records.append({
                    "consumption_id": str(legacy.id), "material_code": legacy.material_code,
                    "quantity_consumed": float(amount), "uom": legacy.uom,
                    "traceability_status": "UNLINKED",
                    "reason": "Historical aggregate consumption has no verified original batch/QR allocation.",
                })

        expected_codes: set[str] = set()
        for item in order.items or []:
            if isinstance(item, dict) and item.get("material_code"):
                expected_codes.add(str(item["material_code"]).strip().upper())
        warnings: list[str] = []
        if not expected_codes:
            warnings.append("Assembly order has no material requirement lines available for completeness comparison.")
        elif not expected_codes.issubset(set(verified_by_material)):
            warnings.append("One or more required material codes have no verified consumption event.")
        if fg_count < 1:
            warnings.append("No serialized finished-good unit is linked to this work order.")
        if any(not entry["supplier"].get("supplier_name") for entry in grouped.values()):
            warnings.append("One or more GRNs have no supplier-name snapshot; a supplier record relationship is not stored on GRN.")
        if unlinked_records:
            warnings.append("Some material consumption records do not have a complete original batch and QR relationship.")
        verified_codes = set(verified_by_material)
        has_any_consumption = bool(event_rows or legacy_rows)
        all_events_linked = len(valid_events) == len(event_rows)
        complete = bool(
            has_any_consumption and event_rows and all_events_linked and not unlinked_records
            and expected_codes and expected_codes.issubset(verified_codes) and fg_count >= 1
        )
        if not has_any_consumption:
            traceability_status = "NOT_AVAILABLE"
        elif complete:
            traceability_status = "COMPLETE"
        elif valid_events:
            traceability_status = "PARTIAL"
        else:
            traceability_status = "UNLINKED"

        consumed_materials = []
        verified_quantities = {}
        for group in grouped.values():
            key = (group["material_code"].strip().upper(), (group["uom"] or "").upper())
            verified_quantities[key] = verified_quantities.get(key, Decimal("0")) + group["quantity_consumed"]
            group["quantity_consumed"] = float(group["quantity_consumed"])
            consumed_materials.append(group)
        requirements = {}
        for item in order.items or []:
            if not isinstance(item, dict) or not isinstance(item.get("material_code"), str):
                continue
            code = item["material_code"].strip()
            if not code:
                continue
            uom = str(item.get("uom") or "").strip()
            key = (code.upper(), uom.upper())
            try:
                required = Decimal(str(item.get("required_quantity")))
                if not required.is_finite() or required < 0:
                    required = None
            except InvalidOperation:
                required = None
            if key in requirements:
                previous = requirements[key]["required_quantity"]
                required = required + previous if required is not None and previous is not None else None
            requirements[key] = {
                "material_code": code,
                "material_name": item.get("material_name") or code,
                "uom": uom,
                "required_quantity": required,
                "verified_quantity": float(verified_quantities.get(key, 0)),
            }
        transport = await section_summary(uow.session, fg.id)
        visit_ids = {section["gate_visit_id"] for section in transport["sections"] if section["gate_visit_id"]}
        if visit_ids:
            visits = (await uow.session.execute(
                select(FinishedGoodsPickupGateVisitModel, FinishedGoodsRequestModel.request_number)
                .join(FinishedGoodsRequestModel, FinishedGoodsRequestModel.id == FinishedGoodsPickupGateVisitModel.request_id)
                .where(FinishedGoodsPickupGateVisitModel.id.in_(visit_ids), FinishedGoodsRequestModel.section_fg_id == fg.id)
            )).all()
            visits_by_id = {visit.id: (visit, request_number) for visit, request_number in visits}
            for section in transport["sections"]:
                match = visits_by_id.get(section["gate_visit_id"])
                if match:
                    visit, request_number = match
                    section["dispatch"] = {
                        "request_number": request_number, "gate_pass_number": visit.gate_pass_number,
                        "vehicle_number": visit.vehicle_number, "exited_at": visit.exited_at.isoformat() if visit.exited_at else None,
                    }
        return {
            "finished_goods": {
                "fg_id": str(fg.id), "fg_batch_number": fg.batch_number,
                "serial_number": fg.serial_number, "product_code": fg.product_code,
                "product_name": fg.product_name, "finished_quantity": float(fg.quantity),
                "uom": fg.uom, "qc_status": qc.status if qc else fg.status,
                "qr_identity": fg.qr_code,
                **transport,
            },
            "assembly": {
                "assembly_order_id": str(order.id), "assembly_order_number": order.order_number,
                "production_status": order.status, "assembly_unit_code": order.assembly_unit_code,
                "serialized_unit_count": fg_count,
            },
            "traceability": {
                "overall_status": traceability_status,
                "total_material_batches": len(all_material_batch_keys),
                "verified_material_batches": len({(key[0], key[1]) for key in grouped}),
                "unlinked_material_records": len(unlinked_records),
                "data_quality_warnings": warnings,
            },
            "consumed_materials": consumed_materials,
            "required_materials": [
                {**row, "required_quantity": float(row["required_quantity"]) if row["required_quantity"] is not None else None}
                for row in requirements.values()
            ],
            "consumption_events": valid_events,
            "unlinked_material_records": unlinked_records,
        }


class FinishedGoodsQrVerificationPayload(BaseModel):
    qr_code: str = Field(..., min_length=3)


@router.post("/finished-goods/{fg_id}/verify-qr")
async def verify_finished_goods_qr(
    fg_id: str,
    payload: FinishedGoodsQrVerificationPayload,
    uow: UnitOfWork = Depends(get_uow),
    current_user: Optional[CurrentUser] = Depends(get_current_user),
):
    async with uow:
        try:
            fg_uuid = uuid.UUID(fg_id)
        except ValueError:
            raise HTTPException(400, "Invalid finished-goods identifier")
        scoped_fg_query = select(AssemblyFinishedGoodsModel).join(
            AssemblyOrderModel, AssemblyOrderModel.id == AssemblyFinishedGoodsModel.assembly_order_id
        ).where(AssemblyFinishedGoodsModel.id == fg_uuid)
        scoped_fg_query = _scope_assembly_orders(scoped_fg_query, current_user)
        fg = (await uow.session.execute(await compatible_fg_read(uow.session, scoped_fg_query))).scalars().first()
        if not fg:
            raise HTTPException(404, "Finished-goods batch not found")
        if fg.status not in ("QC_APPROVED", "AVAILABLE"):
            raise HTTPException(409, "Only QC-approved finished goods can be label verified")
        if payload.qr_code.strip() != (fg.qr_code or "").strip():
            raise HTTPException(422, "Scanned QR does not match this finished-goods batch")
        fg.qr_verified_at = datetime.now()
        fg.qr_verified_by = current_user.username if current_user and current_user.username else "Assembly Operator"
        await uow.commit()
        return {"status": "LABEL_VERIFIED", "fg_id": str(fg.id), "batch_number": fg.batch_number, "verified_at": fg.qr_verified_at.isoformat()}





from app.modules.assembly.infrastructure.sections import assign_section_main_id, generate_sections, section_summary, transition_sections, compatible_fg_read, require_section_schema
from app.modules.assembly.infrastructure.persistence.models import FinishedGoodsSectionModel

@router.get("/supplier/pickup-finished-goods")
async def supplier_pickup_finished_goods(current_user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    if "SUPPLIER" not in {r.upper() for r in current_user.roles}:
        raise HTTPException(403, "Supplier access required")
    async with uow:
        await require_section_schema(uow.session)
        rows = (await uow.session.scalars(select(AssemblyFinishedGoodsModel).order_by(
            AssemblyFinishedGoodsModel.product_name, AssemblyFinishedGoodsModel.posted_at))).all()
        result = []
        for fg in rows:
            summary = await section_summary(uow.session, fg.id)
            reason = None
            if fg.status not in ("QC_APPROVED", "AVAILABLE"):
                reason = "QC approval required"
            elif len(summary["sections"]) != 8:
                reason = "Assembly must create transport sections"
            elif not summary["remaining_sections"]:
                reason = "No available sections for pickup"
            result.append({"id": str(fg.id), "main_fg_id": fg.section_main_id or fg.batch_number or str(fg.id),
                "product_code": fg.product_code, "product_name": fg.product_name,
                "remaining_sections": summary["remaining_sections"], "quantity": summary["remaining_sections"], "uom": fg.uom,
                "dispatch_eligible": reason is None, "eligibility_reason": reason, "qc_status": fg.status})
        return result

@router.get("/fg-loading")
async def fg_loading(current_user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    _require_assembly_traceability_role(current_user)
    async with uow:
        await require_section_schema(uow.session)
        query = (
            select(FinishedGoodsRequestModel, AssemblyFinishedGoodsModel.section_main_id)
            .join(AssemblyFinishedGoodsModel, AssemblyFinishedGoodsModel.id == FinishedGoodsRequestModel.section_fg_id)
            .where(FinishedGoodsRequestModel.status != "CANCELLED")
            .order_by(FinishedGoodsRequestModel.expected_pickup_date, FinishedGoodsRequestModel.request_number)
        )
        unit_scope = _assembly_unit_scope(current_user)
        if isinstance(unit_scope, set):
            query = query.where(FinishedGoodsRequestModel.assembly_unit_code.in_(unit_scope)) if unit_scope else query.where(FinishedGoodsRequestModel.id.is_(None))
        elif isinstance(unit_scope, str):
            query = query.where(FinishedGoodsRequestModel.assembly_unit_code == unit_scope) if unit_scope else query.where(FinishedGoodsRequestModel.id.is_(None))
        rows = (await uow.session.execute(query)).all()
        if not rows:
            return []
        visits = await uow.session.scalars(select(FinishedGoodsPickupGateVisitModel).where(
            FinishedGoodsPickupGateVisitModel.request_id.in_([request.id for request, _ in rows])
        ).order_by(FinishedGoodsPickupGateVisitModel.arrived_at))
        visits_by_request = {}
        for visit in visits:
            visits_by_request.setdefault(visit.request_id, []).append(visit)

        result = []
        for r, main_fg_id in rows:
            request_data = {
                "request_number": r.request_number,
                "expected_pickup_date": r.expected_pickup_date,
                "fg_id": str(r.section_fg_id),
                "main_fg_id": main_fg_id,
                "product_code": r.material_code,
                "product_name": r.material_name,
            }
            request_visits = visits_by_request.get(r.id, [])
            active_visits = [visit for visit in request_visits
                             if visit.status in {"INSIDE_FACILITY", "READY_FOR_GATE_EXIT"}]
            if active_visits:
                summary = await section_summary(uow.session, r.section_fg_id)
                for visit in active_visits:
                    sections = [section for section in summary["sections"]
                                if section["gate_visit_id"] == visit.id
                                or visit.status == "INSIDE_FACILITY" and section["status"] == "AVAILABLE"]
                    result.append({
                        **request_data, **summary, "sections": sections,
                        "gate_pass_number": visit.gate_pass_number, "vehicle_number": visit.vehicle_number,
                        "status": visit.status,
                    })
            if r.status not in {"ALLOCATED", "APPROVED", "READY_FOR_PICKUP"}:
                continue
            visited_vehicles = {normalize_vehicle(visit.vehicle_number) for visit in request_visits}
            assigned = r.transport_entries or [{"vehicle_number": r.vehicle_number}]
            for assignment in assigned:
                vehicle_number = normalize_vehicle(str(assignment.get("vehicle_number") or ""))
                if not vehicle_number or vehicle_number in visited_vehicles:
                    continue
                visited_vehicles.add(vehicle_number)
                result.append({
                    **request_data, "gate_pass_number": None, "vehicle_number": vehicle_number,
                    "status": "AWAITING_GATE_ENTRY", "sections": [],
                })
        return result

class SectionScans(BaseModel):
    qr_identities: List[str] = Field(min_length=1, max_length=8)

@router.post("/fg-loading/{gate_pass}/confirm")
async def confirm_fg_loading(gate_pass: str, payload: SectionScans, current_user: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow)):
    if not {r.upper() for r in current_user.roles}.intersection({"ASSEMBLY", "ASSEMBLY_MANAGER", "ASSEMBLY_OPERATOR", "ADMIN", "SUPERUSER"}):
        raise HTTPException(403, "Assembly loading access required")
    async with uow:
        await require_section_schema(uow.session)
        visit = await uow.session.scalar(select(FinishedGoodsPickupGateVisitModel).where(FinishedGoodsPickupGateVisitModel.gate_pass_number == gate_pass).with_for_update())
        if not visit:
            raise HTTPException(404, "Finished-goods pickup not found")
        if visit.status != "INSIDE_FACILITY" and _assembly_unit_scope(current_user) is None:
            raise HTTPException(409, "Vehicle must be inside facility and not already loaded")
        request = await uow.session.get(FinishedGoodsRequestModel, visit.request_id)
        request_scope = _assembly_unit_scope(current_user)
        if isinstance(request_scope, set) and (not request or (request.assembly_unit_code or "").upper() not in request_scope) or isinstance(request_scope, str) and (not request_scope or not request or (request.assembly_unit_code or "").upper() != request_scope):
            raise HTTPException(404, "Finished-goods request not found")
        if not request:
            raise HTTPException(404, "Finished-goods request not found")
        if not request.section_fg_id:
            raise HTTPException(409, "Legacy pickup uses existing loading workflow")
        if isinstance(request_scope, set):
            fg_unit = await uow.session.scalar(select(AssemblyOrderModel.assembly_unit_code).join(
                AssemblyFinishedGoodsModel, AssemblyFinishedGoodsModel.assembly_order_id == AssemblyOrderModel.id
            ).where(AssemblyFinishedGoodsModel.id == request.section_fg_id))
            if (fg_unit or "").upper() != (request.assembly_unit_code or "").upper():
                raise HTTPException(404, "Finished-goods pickup not found")
        if visit.status != "INSIDE_FACILITY":
            raise HTTPException(409, "Vehicle must be inside facility and not already loaded")
        await transition_sections(uow.session, request.section_fg_id, visit.id, payload.qr_identities, current_user.username)
        visit.status = "READY_FOR_GATE_EXIT"
        uow.session.add(NotificationModel(
            user_role="GATE_SECURITY",
            title="Finished-goods vehicle ready for Gate Exit",
            message=f"Gate pass {visit.gate_pass_number} for vehicle {visit.vehicle_number} has completed loading and is ready for exit verification.",
            link="/gate/finished-goods-pickup-exit",
        ))
        return {"status": visit.status}
