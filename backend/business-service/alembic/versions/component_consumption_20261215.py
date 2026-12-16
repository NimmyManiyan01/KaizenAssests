"""Record component consumption against the existing Child QR putaway lineage."""

from alembic import op
import sqlalchemy as sa

from app.database.base import GUID

revision = "component_consumption_20261215"
down_revision = "hse_phase1_20261215"
branch_labels = None
depends_on = None

TABLE = "assembly_material_consumption_event"
LEGACY_PAIR = "(material_qr IS NULL AND grn_batch_qr_id IS NULL) OR (material_qr IS NOT NULL AND grn_batch_qr_id IS NOT NULL)"
LEGACY_LOOKUP_START = "            SELECT b.batch_number, gl.item_code"
LEGACY_LOOKUP_END = "            PERFORM 1"
COMPONENT_LOOKUP = """            IF NEW.component_putaway_id IS NOT NULL THEN
                SELECT pm.batch_lot INTO v_batch_number
                  FROM putaway_movement pm
                  JOIN material_package_qr q ON q.id = pm.material_package_qr_id
                 WHERE pm.id = NEW.component_putaway_id AND q.kind = 'CHILD'
                   AND q.payload = NEW.material_qr AND pm.material_code = NEW.material_code
                   AND q.payload = NEW.material_code AND pm.batch_lot IS NOT NULL
                 FOR SHARE OF pm, q;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Original Child QR and component putaway do not match' USING ERRCODE = '23514';
                END IF;
            ELSE
"""
LEGACY_CONSUMED = "AND e.grn_batch_id = NEW.grn_batch_id;"
COMPONENT_CONSUMED = """AND (e.grn_batch_id = NEW.grn_batch_id OR e.component_putaway_id IN (
                   SELECT pm.id FROM putaway_movement pm
                    WHERE pm.batch_lot = v_batch_number AND pm.material_code = NEW.material_code
               ));"""
LEGACY_SOURCE = "JOIN grn_batch b ON b.id = e.grn_batch_id"
COMPONENT_SOURCE = """LEFT JOIN grn_batch b ON b.id = e.grn_batch_id
                      LEFT JOIN putaway_movement pm ON pm.id = e.component_putaway_id"""
LEGACY_SOURCE_BATCH = "OLD.batch_lot = b.batch_number"
COMPONENT_SOURCE_BATCH = "OLD.batch_lot = coalesce(b.batch_number, pm.batch_lot)"


def _function(name):
    return op.get_bind().scalar(sa.text("SELECT pg_get_functiondef(CAST(:function_name AS regprocedure))"),
                                {"function_name": name + "()"})


def _replace(body, original, replacement):
    if original not in body:
        raise RuntimeError("Unexpected definition of the installed consumption validator")
    return body.replace(original, replacement)


def _validation(upgrade):
    sql = _function("validate_assembly_material_consumption_event")
    end = sql.index(LEGACY_LOOKUP_END)
    if upgrade:
        start = sql.index(LEGACY_LOOKUP_START)
        sql = sql[:start] + COMPONENT_LOOKUP + sql[start:end] + "            END IF;\n\n" + sql[end:]
        sql = _replace(sql, LEGACY_CONSUMED, COMPONENT_CONSUMED)
    else:
        start = sql.index(COMPONENT_LOOKUP)
        old_start = sql.index(LEGACY_LOOKUP_START, start)
        old_end = sql.rindex("            END IF;\n\n", old_start, end)
        sql = sql[:start] + sql[old_start:old_end] + sql[end:]
        sql = _replace(sql, COMPONENT_CONSUMED, LEGACY_CONSUMED)
    op.execute(sql)
    sql = _function("protect_consumption_source_movement")
    for old, new in ((LEGACY_SOURCE, COMPONENT_SOURCE), (LEGACY_SOURCE_BATCH, COMPONENT_SOURCE_BATCH)):
        sql = _replace(sql, old, new) if upgrade else _replace(sql, new, old)
    op.execute(sql)


def _traceability_view(with_components):
    component_join = """
        LEFT JOIN putaway_movement pm ON pm.id = e.component_putaway_id
        LEFT JOIN material_package_qr child ON child.id = pm.material_package_qr_id
    """ if with_components else ""
    component_check = """
        OR (child.kind = 'CHILD' AND child.payload = e.material_qr
            AND pm.material_code = e.material_code AND pm.batch_lot IS NOT NULL)
    """ if with_components else ""
    op.execute(f"""
        CREATE OR REPLACE VIEW assembly_material_consumption_traceability AS
        SELECT 'AGGREGATE' AS record_type, c.id AS consumption_id, c.assembly_order_id,
               c.material_code, NULL AS grn_batch_id, NULL AS grn_batch_qr_id,
               NULL AS material_qr, c.actual_consumed, c.uom,
               c.recorded_at AS consumed_at, c.recorded_by, 'UNLINKED' AS traceability_status
          FROM assembly_material_consumption c
        UNION ALL
        SELECT 'EVENT', e.id, e.assembly_order_id, e.material_code, e.grn_batch_id,
               e.grn_batch_qr_id, e.material_qr, e.actual_consumed, e.uom, e.consumed_at, e.recorded_by,
               CASE WHEN EXISTS (
                   SELECT 1 FROM grn_batch_qr q WHERE q.id = e.grn_batch_qr_id
                     AND q.batch_id = e.grn_batch_id AND q.qr_code = e.material_qr
                     AND upper(trim(q.item_code)) = upper(trim(e.material_code))
               ) {component_check} THEN 'VERIFIED' ELSE 'INCOMPLETE' END
          FROM assembly_material_consumption_event e
          {component_join}
    """)


def upgrade():
    op.add_column(TABLE, sa.Column("component_putaway_id", GUID(), nullable=True))
    op.create_foreign_key("fk_consumption_component_putaway", TABLE, "putaway_movement", ["component_putaway_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_consumption_component_putaway", TABLE, ["component_putaway_id"])
    op.alter_column(TABLE, "grn_batch_id", nullable=True)
    op.drop_constraint("ck_assembly_consumption_event_qr_pair", TABLE, type_="check")
    op.create_check_constraint("ck_assembly_consumption_event_qr_pair", TABLE,
        f"(component_putaway_id IS NULL AND grn_batch_id IS NOT NULL AND ({LEGACY_PAIR})) OR "
        "(component_putaway_id IS NOT NULL AND grn_batch_id IS NULL AND grn_batch_qr_id IS NULL AND material_qr IS NOT NULL)")
    if op.get_bind().dialect.name == "postgresql":
        _validation(True)
        _traceability_view(True)


def downgrade():
    if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {TABLE} WHERE component_putaway_id IS NOT NULL")):
        raise RuntimeError("Cannot remove the Child QR lineage of recorded consumption events.")
    if op.get_bind().dialect.name == "postgresql":
        _traceability_view(False)
        _validation(False)
    op.drop_constraint("ck_assembly_consumption_event_qr_pair", TABLE, type_="check")
    op.create_check_constraint("ck_assembly_consumption_event_qr_pair", TABLE, LEGACY_PAIR)
    op.alter_column(TABLE, "grn_batch_id", nullable=False)
    op.drop_index("ix_consumption_component_putaway", table_name=TABLE)
    op.drop_constraint("fk_consumption_component_putaway", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "component_putaway_id")
