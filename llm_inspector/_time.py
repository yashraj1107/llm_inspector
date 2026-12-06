"""Internal UTC helpers producing naive UTC datetimes without deprecation warnings."""

import datetime


def utcnow_naive() -> datetime.datetime:
    """Return current UTC time as a naive datetime (identical isoformat to utcnow())."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def utcfromtimestamp_naive(ts: float) -> datetime.datetime:
    """Convert a POSIX timestamp to a naive UTC datetime (replacing utcfromtimestamp())."""
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).replace(tzinfo=None)
