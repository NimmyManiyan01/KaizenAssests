"""WareHub's calendar and display timezone. Persisted timestamps use UTC."""

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def in_ist(value: datetime) -> datetime:
    utc_or_aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return utc_or_aware.astimezone(IST)


def ist_today() -> date:
    return datetime.now(IST).date()
