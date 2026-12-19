"""HSE reminders stored in the existing in-app notification feed."""

from datetime import date

from sqlalchemy import select, text

from app.common.business_time import ist_today
from app.common.persistence.models import NotificationModel
from app.database.session import session_scope
from app.modules.hse.models import HseRecord
from app.modules.hse.phase2 import latest_completed_inspections, reminder_days, visible_status

REMINDER_TYPE = "HSE_INSPECTION_EXPIRY"
OVERDUE_ACTION_TYPE = "HSE_OVERDUE_CORRECTIVE_ACTION"


async def generate_inspection_reminders(db, today=None):
    today = today or ist_today()
    if db.get_bind().dialect.name == "postgresql":
        # Serialize concurrent scheduler workers through commit.
        await db.execute(text("SELECT pg_advisory_xact_lock(437927402)"))
    rows = (await db.scalars(select(HseRecord).where(HseRecord.module == "inspections"))).all()
    latest = latest_completed_inspections([{"record": row} for row in rows])
    intervals = reminder_days()
    count = 0
    for row in rows:
        status = visible_status(row, today)
        if row.id not in latest or status not in ("Expiring Soon", "Expired"):
            continue
        expiry = date.fromisoformat(row.data["expiry_date"])
        remaining = (expiry - today).days
        # Use the threshold already reached, so a day of downtime cannot lose an alert.
        expired = status == "Expired"
        stage = "expired" if expired else min(day for day in intervals if day >= remaining)
        message = (f"{row.number} expired on {expiry.isoformat()}. Do not use the equipment until it is recertified."
                   if expired else f"{row.number} expires {expiry.isoformat()} ({remaining} days remaining).")
        for role in ("SAFETY_ENGINEER", "HEAD_ADMIN"):
            key = f"hse-expiry:{row.id}:{expiry}:{stage}:{role}"
            if await db.scalar(select(NotificationModel.id).where(NotificationModel.idempotency_key == key).limit(1)):
                continue
            db.add(NotificationModel(
                user_role=role, title="HSE inspection certificate expired" if expired else "HSE inspection certificate expiry",
                message=message,
                link="/hse?tab=inspections", notification_type=REMINDER_TYPE, idempotency_key=key,
            ))
            count += 1
    await db.flush()
    return count


async def generate_overdue_action_reminders(db, today=None):
    today = today or ist_today()
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(437927402)"))
    rows = (await db.scalars(select(HseRecord).where(
        HseRecord.module.in_(("observations", "incidents", "near-misses")),
    ))).all()
    count = 0
    for row in rows:
        due = row.data.get("target_date")
        if not due or due >= today.isoformat() or visible_status(row, today) == "Closed":
            continue
        for role in ("SAFETY_ENGINEER", "HEAD_ADMIN"):
            key = f"hse-overdue:{row.number}:{due}:{role}"
            if await db.scalar(select(NotificationModel.id).where(NotificationModel.idempotency_key == key).limit(1)):
                continue
            db.add(NotificationModel(
                user_role=role, title="HSE corrective action overdue",
                message=f"{row.number} corrective action was due {due}.",
                link=f"/hse?tab={row.module}", notification_type=OVERDUE_ACTION_TYPE,
                idempotency_key=key,
            ))
            count += 1
    await db.flush()
    return count


async def remind_inspection_expiry():
    async with session_scope() as db:
        await generate_inspection_reminders(db)
        await generate_overdue_action_reminders(db)


def schedule_inspection_reminders(scheduler):
    scheduler.add_job(remind_inspection_expiry, "interval", hours=1, id="hse-inspection-expiry",
                      max_instances=1, coalesce=True)
