from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


def calling_open(now: datetime) -> bool:
    if now.tzinfo is None:
        raise ValueError("Clock must return a timezone-aware datetime")
    local = now.astimezone(IST).time()
    return time(9) <= local < time(21)


def next_open(now: datetime) -> datetime:
    local = now.astimezone(IST)
    opening = datetime.combine(local.date(), time(9), IST)
    if local >= opening:
        opening += timedelta(days=1)
    return opening.astimezone(timezone.utc)
