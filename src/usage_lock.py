"""Account-owned device-local usage schedules."""


def default_usage_lock(is_admin=False):
    return {"enabled": bool(is_admin), "start": "00:00", "end": "05:00"}


def admin_schedule_valid(preferences):
    if not preferences["enabled"]:
        return False
    start, end = (
        int(value[:2]) * 60 + int(value[3:])
        for value in (preferences["start"], preferences["end"])
    )
    return min(start, 1440 - start) <= 60 and abs(end - 300) <= 60


def usage_preferences(user):
    is_admin = getattr(user, "is_admin", False)
    preferences = getattr(user, "usage_lock", None)
    if preferences and (not is_admin or admin_schedule_valid(preferences)):
        return preferences
    return default_usage_lock(is_admin)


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
