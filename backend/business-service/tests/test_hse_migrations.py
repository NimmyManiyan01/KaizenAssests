"""The HSE revisions must build the current schema on an empty database."""

import importlib.util
from datetime import date
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.modules.hse.models import (
    HseAttachment, HseEquipmentCategory, HseEquipmentCounter, HseMasterData, HseRecord, PermitImage, PermitTemplate, WorkPermit, WorkPermitHistory,
)

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def revision(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hse_revisions_build_the_current_schema_from_empty():
    with sa.create_engine("sqlite://").connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            for name in ("hse_phase1_20261215", "hse_phase2_records",
                         "hse_phase1_work_permit_enhancement_20261217", "hse_permit_board_20261218", "hse_equipment_tracking_20261219",
                         "hse_equipment_categories_20261220"):
                revision(name).upgrade()
        inspector = sa.inspect(connection)
        for model in (PermitTemplate, WorkPermit, WorkPermitHistory, HseRecord, HseAttachment, PermitImage, HseMasterData,
                      HseEquipmentCounter, HseEquipmentCategory):
            table = model.__table__
            actual = {column["name"]: column["nullable"] for column in inspector.get_columns(table.name)}
            assert actual == {column.name: column.nullable for column in table.columns}, table.name
        templates = connection.execute(sa.select(PermitTemplate.__table__)).mappings().all()
        assert len(templates) == 6
        for template in templates:
            assert template["version"] == 2 and template["demo_only"], template["code"]
            assert template["field_schema"]["scope"] and len(template["checks"]) >= 10
            assert len({check["id"] for check in template["checks"]}) == len(template["checks"])


def test_free_text_categories_are_mapped_and_their_original_text_is_kept():
    with sa.create_engine("sqlite://").connect() as connection:
        records = HseRecord.__table__
        HseRecord.metadata.create_all(connection, tables=[records])
        expected = {
            "Lifting": "Lifting Equipment", "lft": "Lifting Equipment", "Forklift": "Material Handling",
            "Pressure vessels ": "Pressure Vessels", "Electric drill": "Power Tools", "Scaffolding": "Access Equipment",
            "Fire extinguisher": "Fire Fighting Equipment", "Furniture": "Other", "Machinery": "Machinery",
        }
        for index, text in enumerate(expected):
            connection.execute(records.insert().values(
                id=uuid4(), number=f"EQ-{index}", module="equipment", title=text, location="F", event_date=date(2026, 1, 1),
                status="Active", data={"category": text, "responsible": "F"}, created_by="F"))
        connection.execute(records.insert().values(
            id=uuid4(), number="TRN-1", module="training", title="Training", location="F", event_date=date(2026, 1, 1),
            status="Planned", data={"category": "Lifting"}, created_by="F"))
        with Operations.context(MigrationContext.configure(connection)):
            revision("hse_equipment_categories_20261220").upgrade()
        saved = {row.title: row for row in connection.execute(sa.select(records))}
        assert {text: saved[text].data["category"] for text in expected} == expected
        assert saved["Forklift"].data == {"category": "Material Handling", "responsible": "F", "_original_category": "Forklift"}
        assert saved["Forklift"].number == "EQ-2" and "_original_category" not in saved["Machinery"].data
        assert saved["Training"].data == {"category": "Lifting"}
        codes = dict(connection.execute(sa.select(HseEquipmentCategory.code, HseEquipmentCategory.name)).all())
        assert len(codes) == 9 and codes["LFT"] == "Lifting Equipment"
