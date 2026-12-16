from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.hse.models import WorkPermit
from app.modules.hse.router import _available_actions, _read, _status, _write
from app.security.dependencies import CurrentUser
from app.security.system_admin_scope import permits_head_admin_request, permits_safety_engineer_request


def staff(role, account_id=None):
    return CurrentUser(subject="fixture", username="fixture", roles=[role], permissions=[], raw_claims={},
                       staff_account_id=str(account_id or uuid4()), session_id=str(uuid4()))


@pytest.mark.parametrize("path", [
    "/api/storage/putaway-tasks", "/api/receiving/grn", "/api/gate/asns", "/api/v1/admin/users", "/api/v1/reports/catalog",
])
def test_safety_session_has_no_wms_access(path):
    assert not permits_safety_engineer_request(path, "GET")
    assert not permits_safety_engineer_request(path, "POST")


def test_hse_monitoring_and_write_authorization():
    path = "/api/v1/hse/permits"
    assert permits_safety_engineer_request(path, "POST")
    assert permits_safety_engineer_request("/api/v1/auth/refresh", "POST")
    assert permits_head_admin_request(path, "GET")
    assert not permits_head_admin_request(path, "POST")
    assert _read(staff("HEAD_ADMIN")).roles == ["HEAD_ADMIN"]
    assert _write(staff("SAFETY_ENGINEER")).roles == ["SAFETY_ENGINEER"]
    with pytest.raises(HTTPException, match="read-only"):
        _write(staff("HEAD_ADMIN"))
    with pytest.raises(HTTPException, match="requires"):
        _read(staff("WAREHOUSE_MANAGER"))


def test_expired_permits_cannot_transition_and_creators_cannot_approve():
    start = datetime.now(timezone.utc)
    creator_id = uuid4()
    permit = WorkPermit(created_by_id=creator_id, status="Pending Approval",
                        starts_at=start, ends_at=start + timedelta(hours=1))
    creator = staff("SAFETY_ENGINEER", creator_id)
    reviewer = staff("SAFETY_ENGINEER")
    assert _available_actions(permit, creator, start) == []
    assert _available_actions(permit, reviewer, start) == ["approve", "reject"]
    assert _available_actions(permit, staff("HEAD_ADMIN"), start) == []
    permit.status = "Active"
    assert _status(permit, permit.ends_at) == "Expired"
    assert _available_actions(permit, reviewer, permit.ends_at) == []
    permit.status = "Closed"
    assert _status(permit, permit.ends_at) == "Closed"
