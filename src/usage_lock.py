"""Account-owned device-local usage schedules."""

from datetime import datetime
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import has_request_context, request


def device_local_now():
    name = (
        unquote(request.cookies.get("marinkino_device_timezone", ""))
        if has_request_context()
        else ""
    )
    try:
        zone = ZoneInfo(name) if name and len(name) <= 100 else None
    except (ZoneInfoNotFoundError, ValueError):
        zone = None
    return datetime.now(zone or ZoneInfo("Europe/Ljubljana"))


def default_usage_lock(is_admin=False):
    return {"enabled": bool(is_admin), "start": "00:00", "end": "05:00"}


def admin_schedule_valid(preferences):
    if not preferences["enabled"]:
        return False
    start, end = (
        int(value[:2]) * 60 + int(value[3:])
        for value in (preferences["start"], preferences["end"])
    )
    # Every valid interval contains 01:00–04:00; extensions are unrestricted.
    return start == end or ((start <= 60 or start > end) and end >= 240)


def _admin_baseline(preferences):
    # Extending a nearly full-day interval can produce a full-day baseline.
    if preferences["start"] == preferences["end"]:
        return {
            "enabled": True,
            "start": preferences["start"],
            "end": preferences["end"],
        }
    return {
        "enabled": True,
        "start": (
            "00:00" if "00:00" < preferences["start"] <= "01:00"
            else preferences["start"]
        ),
        "end": max(preferences["end"], "05:00"),
    }


def admin_schedule_for_storage(preferences, local=None):
    """Persist stricter boundaries; date any relaxation beyond defaults."""
    baseline = _admin_baseline(preferences)
    if baseline != preferences:
        baseline["temporary"] = {
            **preferences,
            "date": (local or device_local_now()).date().isoformat(),
        }
    return baseline


def usage_preferences(user, local=None):
    return resolve_usage_preferences(
        getattr(user, "usage_lock", None),
        getattr(user, "is_admin", False),
        local=local,
    )


def resolve_usage_preferences(preferences, is_admin=False, local=None):
    if preferences and not is_admin:
        return preferences
    if not preferences or not admin_schedule_valid(preferences):
        return default_usage_lock(is_admin)
    # Undated relaxations from older releases must not become permanent.
    baseline = _admin_baseline(preferences)
    temporary = preferences.get("temporary")
    if (
        temporary
        and temporary.get("date")
        == (local or device_local_now()).date().isoformat()
        and admin_schedule_valid(temporary)
    ):
        return {
            "enabled": True,
            "start": temporary["start"],
            "end": temporary["end"],
            "temporary_date": temporary["date"],
            "fallback": baseline,
        }
    return baseline


def is_locked(preferences, local):
    if not preferences["enabled"]:
        return False
    start, end = (
        int(value[:2]) * 60 + int(value[3:])
        for value in (preferences["start"], preferences["end"])
    )
    minute = local.hour * 60 + local.minute
    return (
        start <= minute < end
        if start < end
        else minute >= start or minute < end
    )


def lock_warning(preferences):
    return (
        "Nočni počitek: vsebine so med "
        f"{preferences['start']} in {preferences['end']} "
        "po uri tvoje naprave zaklenjene. Blog in uporabniške "
        "nastavitve ostanejo dostopni."
    )
