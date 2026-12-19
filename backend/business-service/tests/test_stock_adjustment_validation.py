from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database.session import get_uow
from app.modules.storage.infrastructure.api.inventory_router import (
    ADJUSTMENT_REASONS,
    StockAdjustmentCreateRequest,
    inventory_router,
)
from app.security.dependencies import get_current_user

ENDPOINT = "/api/storage/inventory/stock-adjustments"
PAYLOAD = {
    "material_code": "VAL-MAT-001",
    "location_code": "VAL-BIN-001",
    "batch_number": "VAL-BATCH-001",
    "adjustment_quantity": "1.2500",
    "reason": "Data Correction",
}


@pytest.fixture
def inventory_client():
    execute = AsyncMock()
    app = FastAPI()
    app.include_router(inventory_router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="synthetic")
    app.dependency_overrides[get_uow] = lambda: SimpleNamespace(session=SimpleNamespace(execute=execute))
    with TestClient(app) as client:
        yield client, execute


@pytest.mark.parametrize(
    ("field", "value", "error_type"),
    [
        ("material_code", "   ", "string_too_short"),
        ("material_code", "X" * 65, "string_too_long"),
        ("material_code", "MAT\x00-001", "string_pattern_mismatch"),
        ("batch_number", "B" * 65, "string_too_long"),
        ("location_code", "X" * 129, "string_too_long"),
        ("adjustment_quantity", "abc", "decimal_parsing"),
        ("adjustment_quantity", True, "decimal_type"),
        ("adjustment_quantity", "NaN", "finite_number"),
        ("adjustment_quantity", "0", "value_error"),
        ("adjustment_quantity", "1.00001", "decimal_max_places"),
        ("adjustment_quantity", "100000000000000", "decimal_whole_digits"),
        ("reason", "unlisted", "literal_error"),
        ("notes", "x" * 2001, "string_too_long"),
        ("notes", "note\x00", "string_pattern_mismatch"),
        ("evidence_url", "/media/proof.png", "url_parsing"),
        ("evidence_url", "https://user:password@example.invalid/proof", "value_error"),
        ("evidence_url", "https://example.invalid/" + "a" * 500, "string_too_long"),
        ("unexpected", True, "extra_forbidden"),
    ],
)
def test_invalid_stock_adjustment_stops_before_inventory_queries(inventory_client, field, value, error_type):
    client, execute = inventory_client
    response = client.post(ENDPOINT, json=PAYLOAD | {field: value})
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", field]
    assert error["type"] == error_type
    execute.assert_not_awaited()


def test_missing_reason_stops_before_inventory_queries(inventory_client):
    client, execute = inventory_client
    response = client.post(ENDPOINT, json={key: value for key, value in PAYLOAD.items() if key != "reason"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "missing"
    execute.assert_not_awaited()


def test_unknown_balance_returns_404_after_one_query(inventory_client):
    client, execute = inventory_client
    execute.return_value = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    response = client.post(ENDPOINT, json=PAYLOAD)
    assert response.status_code == 404
    execute.assert_awaited_once()


@pytest.mark.parametrize("quantity", ["1.2500", 1.25, "-1.2500", -1.25])
def test_supported_decimals_and_adjustment_reasons(quantity):
    assert ADJUSTMENT_REASONS == [
        "Cycle Count Variance", "Damage", "Loss", "Data Correction",
        "UOM Correction", "Approved Write-Off", "Other",
    ]
    for reason in ADJUSTMENT_REASONS:
        request = StockAdjustmentCreateRequest.model_validate(PAYLOAD | {
            "material_code": " VAL-MAT-001 ",
            "adjustment_quantity": quantity,
            "reason": reason,
            "notes": "x" * 2000,
            "evidence_url": "https://example.invalid/proof",
        })
        assert request.material_code == PAYLOAD["material_code"]
        assert request.adjustment_quantity == Decimal(str(quantity))
