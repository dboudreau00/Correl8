"""A time of day, said so that nobody has to guess where it was read: as entered with its distance from UTC, and in UTC.

A date alone stays a date. Nothing here knows time zones by name: an offset is what a log line, a chat export or a block
explorer gives, and unlike a zone's rules it does not change afterwards.
"""
from __future__ import annotations

import datetime as dt


def offset_words(minutes: int) -> str:
    sign, m = ("-" if minutes < 0 else "+"), abs(minutes)
    return f"UTC{sign}{m // 60:02d}:{m % 60:02d}"


def _day(d) -> str:
    return f"{d.day} {d:%b %Y}"


def _both(local: dt.datetime, offset: int) -> str:
    """"4 Mar 2026, 01:30 UTC+02:00 (3 Mar 2026, 23:30 UTC)", and the day once where it is the same on both clocks."""
    utc = local.astimezone(dt.UTC)
    if offset == 0:
        return f"{_day(utc)}, {utc:%H:%M} UTC"
    return f"{_day(local)}, {local:%H:%M} {offset_words(offset)} ({'' if utc.date() == local.date() else _day(utc) + ', '}{utc:%H:%M} UTC)"


def moment(at, offset: int | None) -> str:
    """The date of a piece of material. `at` is the instant, or its ISO text as a frozen version keeps it, and `offset` the
    minutes east of UTC it was read at, None when only the day is known."""
    if not at:
        return ""
    at = dt.datetime.fromisoformat(at) if isinstance(at, str) else at
    if offset is None:
        return _day(at.astimezone(dt.UTC) if at.tzinfo else at)
    return _both(at.astimezone(dt.timezone(dt.timedelta(minutes=offset))), offset)


def _clock(day, time, offset: int) -> str:
    day = dt.date.fromisoformat(day) if isinstance(day, str) else day
    time = dt.time.fromisoformat(time) if isinstance(time, str) else time
    return _both(dt.datetime.combine(day, time, dt.timezone(dt.timedelta(minutes=offset))), offset)


def event_times(e: dict) -> str:
    """The time of day of an event, for beside its date, or "" when none was given. From a row or from a frozen version,
    which may be older than times of day and hold none of these keys."""
    if not e.get("starts_time"):
        return ""
    offset = e.get("utc_offset") or 0
    start = _clock(e["starts_on"], e["starts_time"], offset)
    return f"{start} to {_clock(e.get('ends_on') or e['starts_on'], e['ends_time'], offset)}" if e.get("ends_time") else start


def instant(e: dict) -> dt.datetime | None:
    """When an event with a time of day began, in UTC, for putting things in order."""
    if not e.get("starts_time"):
        return None
    day = dt.date.fromisoformat(e["starts_on"]) if isinstance(e["starts_on"], str) else e["starts_on"]
    time = dt.time.fromisoformat(e["starts_time"]) if isinstance(e["starts_time"], str) else e["starts_time"]
    return dt.datetime.combine(day, time, dt.timezone(dt.timedelta(minutes=e.get("utc_offset") or 0))).astimezone(dt.UTC)
