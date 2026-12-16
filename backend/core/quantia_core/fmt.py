"""Formatting and time helpers (Panama time, USD)."""

from datetime import datetime, timedelta, timezone

PANAMA = timezone(timedelta(hours=-5), "America/Panama")


def now() -> datetime:
    return datetime.now(PANAMA)


def iso(dt: datetime) -> str:
    return dt.astimezone(PANAMA).isoformat(timespec="seconds")


def parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=PANAMA)
    return dt.astimezone(PANAMA)


def usd(v: float) -> str:
    """USD 4,956.00 / USD 60.00 (always two decimals, en-US grouping like the console)."""
    return f"USD {v:,.2f}"


def usd_short(v: float) -> str:
    """USD 4,956 / USD 60 for prose; keeps cents below USD 100 when there are any."""
    if v < 100 and v != int(v):
        return f"USD {v:,.2f}"
    return f"USD {v:,.0f}"
