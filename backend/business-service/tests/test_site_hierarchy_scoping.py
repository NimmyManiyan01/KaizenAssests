from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_uow
from app.modules.admin.infrastructure.api.router import router as admin_router
from app.modules.assembly.infrastructure.api.router import (
    _assembly_unit_scope,
    _require_assembly_unit,
    _scope_assembly_orders,
)
from app.modules.assembly.infrastructure.persistence.models import AssemblyOrderModel
from app.modules.reporting.router import access, scope_condition, REGISTRY
from app.security.dependencies import CurrentUser, get_current_user
from app.security.system_admin_scope import permits_head_admin_request
from app.security.administrative_policy import HEAD_ADMIN_ASSIGNABLE_ROLES
from app.security.site_operations import permits_site_request


@pytest.mark.parametrize("read_path,write_path", [
    ("material-requests", "material-requests"),
    ("production/orders", "orders/order/start-production"),
    ("quality/inspections", "quality/inspect"),
    ("finished-goods", "finished-goods/batch/verify-qr"),
    ("supplier/finished-goods-dispatch-requests", "fg-loading/pass/confirm"),
])
def test_manager_monitors_and_engineer_operates(read_path, write_path):
    for role in ("SITE_MANAGER", "SITE_ENGINEER"):
        assert permits_site_request(role, "/api/v1/assembly/" + read_path, "GET")
    assert not permits_site_request("SITE_MANAGER", "/api/v1/assembly/" + write_path, "POST")
    assert permits_site_request("SITE_ENGINEER", "/api/v1/assembly/" + write_path, "POST")


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/admin/site-hierarchy/projects"),
    ("POST", "/api/v1/admin/site-hierarchy/projects/123/units"),
    ("POST", "/api/v1/admin/site-hierarchy/engineers"),
    ("PATCH", "/api/v1/admin/site-hierarchy/engineers/123"),
])
def test_hierarchy_changes_require_manager_role(method, path):
    assert permits_site_request("SITE_MANAGER", path, method)
    assert not permits_site_request("SITE_ENGINEER", path, method)


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/assembly/products"),
    ("POST", "/api/v1/assembly/material-requests/request/approve"),
    ("POST", "/api/v1/assembly/material-requests/request/warehouse-issue"),
    ("POST", "/api/v1/assembly/material-requests/picking-tasks/task/complete"),
    ("GET", "/api/v1/assembly-requisitions"),
    ("POST", "/api/v1/assembly-requisitions"),
    ("GET", "/api/dispatches"),
    ("POST", "/api/dispatches/00000000-0000-0000-0000-000000000000/dispatch"),
])
def test_engineers_cannot_bypass_scope_through_legacy_or_other_role_routes(method, path):
    assert not permits_site_request("SITE_ENGINEER", path, method)


def engineer(codes):
    return CurrentUser(
        subject="EMP-ENGINEER", username="engineer", roles=["ASSEMBLY"], permissions=[],
        raw_claims={"account_role": "SITE_ENGINEER", "assigned_assembly_unit_codes": codes},
        staff_account_id=str(uuid4()),
    )


def test_engineer_scope_limits_all_assembly_orders_to_assigned_units():
    actor = engineer(["UNIT-01", "UNIT-03"])
    scope = _assembly_unit_scope(actor)
    assert scope == {"UNIT-01", "UNIT-03"}
    sql = str(_scope_assembly_orders(select(AssemblyOrderModel), actor).compile(compile_kwargs={"literal_binds": True}))
    assert "assembly_unit_code IN (" in sql and "'UNIT-01'" in sql and "'UNIT-03'" in sql
    _require_assembly_unit(SimpleNamespace(assembly_unit_code="UNIT-03"), actor)
    with pytest.raises(Exception) as error:
        _require_assembly_unit(SimpleNamespace(assembly_unit_code="UNIT-02"), actor)
    assert getattr(error.value, "status_code", None) == 404


def test_engineer_without_assignments_fails_closed_and_manager_is_facility_scoped():
    actor = engineer([])
    sql = str(_scope_assembly_orders(select(AssemblyOrderModel), actor).compile(compile_kwargs={"literal_binds": True}))
    assert "assembly_order.id IS NULL" in sql
    manager = CurrentUser("EMP-MANAGER", "manager", ["ASSEMBLY_MANAGER"], [], {"account_role": "SITE_MANAGER"})
    assert _assembly_unit_scope(manager) is None


@pytest.mark.asyncio
async def test_engineer_reports_resolve_only_active_unit_assignments():
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=uuid4()),
        scalars=AsyncMock(return_value=["UNIT-01", "UNIT-03"]),
    )
    modules, supplier_id, warehouse_id, units = await access(engineer([]), session)
    assert modules == {"assembly"}
    assert supplier_id is None and warehouse_id is None
    assert units == {"UNIT-01", "UNIT-03"}
    where = scope_condition(REGISTRY["orders"], None, None, units)
    sql = str(select(AssemblyOrderModel).where(*where).compile(compile_kwargs={"literal_binds": True}))
    assert "assembly_unit_code IN (" in sql and "'UNIT-01'" in sql and "'UNIT-03'" in sql


def test_site_engineers_are_not_head_assignable_and_head_cannot_write_hierarchy():
    assert "SITE_ENGINEER" not in HEAD_ADMIN_ASSIGNABLE_ROLES
    assert permits_head_admin_request("/api/v1/admin/site-hierarchy/projects", "GET")
    assert not permits_head_admin_request("/api/v1/admin/site-hierarchy/projects", "POST")
    assert not permits_head_admin_request("/api/v1/admin/site-hierarchy/projects/123/units", "POST")


@pytest.mark.parametrize("role,claims,expected", [
    ("HEAD_ADMIN", {}, 403),
    ("ASSEMBLY", {"account_role": "SITE_ENGINEER"}, 403),
])
def test_non_site_manager_cannot_create_projects(role, claims, expected):
    user = CurrentUser("actor", "actor", [role], [], claims, staff_account_id=str(uuid4()))
    app = FastAPI()
    app.include_router(admin_router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_uow] = lambda: SimpleNamespace(session=AsyncMock())
    response = TestClient(app).post("/api/v1/admin/site-hierarchy/projects", json={"name": "Project One"})
    assert response.status_code == expected
