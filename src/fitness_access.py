"""Enforce account usage schedules and cache administrator fitness access."""

import sqlite3
from threading import RLock
from time import monotonic
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import (
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    request,
    session,
    url_for,
)
from flask_login import current_user

import fitness
from fitness import DEFAULT_DATABASE, database, read_state
from usage_lock import (
    is_locked,
    lock_warning,
    usage_preferences,
)

CACHE_SECONDS = 15 * 60
ESSENTIAL_ENDPOINTS = frozenset(
    {
        "static",
        "csrf_token",
        "app_version",
        "auth.login",
        "auth.logout",
        "auth.welcome",
        "auth.forgot_password",
        "auth.reset_password",
        "auth.change_password",
        "auth.account_settings",
        "auth.usage_locked",
        "auth.change_email",
        "auth.confirm_email",
        "movies.watch_history",
        "admin.clear_view_as",
    }
)


def device_night_locked():
    """The browser supplies its zone; its clock handles the first visit."""
    name = request.cookies.get("marinkino_device_timezone", "")
    if not name or len(name) > 100:
        return False
    try:
        local = fitness.now_local().astimezone(ZoneInfo(unquote(name)))
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return is_locked(usage_preferences(current_user, local=local), local)


class AccessCache:
    def __init__(self):
        self.lock = RLock()
        self.entries = {}

    def remember(self, user_id, progress):
        with self.lock:
            self.entries[user_id] = (
                monotonic() + CACHE_SECONDS,
                fitness.now_local().date(),
                progress,
            )

    def invalidate(self, user_id):
        with self.lock:
            self.entries.pop(user_id, None)

    def get(self, user_id, is_admin=False):
        with self.lock:
            cached = self.entries.get(user_id)
            now = monotonic()
            if (
                cached
                and cached[0] > now
                and cached[1] == fitness.now_local().date()
            ):
                return cached[2]
            path = current_app.config.get("FITNESS_DATABASE", DEFAULT_DATABASE)
            with database(path) as connection:
                state = read_state(connection, user_id, is_admin=is_admin)
            progress = {
                **state["plan_progress"],
                "weighing_status": state["weighing_status"],
            }
            if progress["weighing_status"]["locked"]:
                progress["allowed"] = False
            self.remember(user_id, progress)
            return progress


def access_cache():
    cache = current_app.extensions.get("fitness_access")
    if cache is None:
        cache = current_app.extensions["fitness_access"] = AccessCache()
    return cache


def remember_progress(progress, weighing):
    access = {
        **progress,
        "weighing_status": fitness.weighing_status(weighing),
    }
    if access["weighing_status"]["locked"]:
        access["allowed"] = False
    access_cache().remember(current_user.get_id(), access)
    g.fitness_access = access


def init_fitness_access(app):
    app.extensions["fitness_access"] = AccessCache()

    @app.before_request
    def require_planned_activity():
        if (
            g.get("restricted")
            or request.blueprint in {"site", "site_internal"}
            or not current_user.is_authenticated
            or request.endpoint in ESSENTIAL_ENDPOINTS
            or request.blueprint in {"fitness", "legacy_fitness"}
        ):
            return None
        blog = request.blueprint == "blog" or (
            request.blueprint == "admin"
            and (
                request.path == "/admin/blog"
                or request.path.startswith("/admin/blog/")
            )
        )
        if blog and not current_user.is_admin:
            return None
        night = not blog and device_night_locked()
        progress = None
        if not night:
            try:
                progress = access_cache().get(
                    current_user.get_id(), is_admin=current_user.is_admin
                )
            except (sqlite3.Error, OSError):
                current_app.logger.exception(
                    "Fitness access check unavailable"
                )
                return jsonify(
                    error="Preverjanje zdravja ni uspelo. Odpri Zdravje.",
                    fitness_url=url_for("fitness.panel"),
                ), 503
            enforced = current_user.is_admin or progress["enforce_activity"]
            if not enforced:
                return None
            g.fitness_access = progress
            weighing_locked = progress["weighing_status"]["locked"]
            if progress["allowed"] and not weighing_locked:
                return None
        # View-as must not bypass the condition or trap the owner in redirects.
        session.pop("view_as", None)
        fitness_url = url_for(
            "auth.usage_locked" if night else "fitness.panel"
        )
        night_warning = lock_warning(usage_preferences(current_user))
        if (
            request.method not in ("GET", "HEAD")
            or request.is_json
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or request.accept_mimetypes.best == "application/json"
        ):
            response = jsonify(
                error=night_warning
                if night
                else (
                    "Od zadnjega tehtanja sta minila več kot dva meseca. "
                    "Zabeleži novo meritev teže za odklep ostalih vsebin."
                    if weighing_locked
                    else (
                        f"Zabeleži vsaj {progress['endurance_count']} "
                        f"tekov/kolesarjenj v "
                        f"{progress['endurance_days']} dneh "
                        f"in {progress['strength_count']} vadb za moč/kardio "
                        f"v {progress['strength_days']} dneh."
                    )
                ),
                fitness_url=fitness_url,
                progress=progress,
            )
            response.status_code = 423
        else:
            warning = (
                night_warning
                if night
                else (
                    "Ostale vsebine so zaklenjene. "
                    "Zabeleži novo meritev teže; od zadnjega tehtanja sta "
                    "minila več kot dva meseca."
                    if weighing_locked
                    else (
                        "Ostale vsebine so zaklenjene. "
                        f"Zabeleži vsaj {progress['endurance_count']} "
                        f"tekov/kolesarjenj v "
                        f"{progress['endurance_days']} dneh "
                        f"in {progress['strength_count']} vadb za moč/kardio "
                        f"v {progress['strength_days']} dneh."
                    )
                )
            )
            if request.method == "GET" and (
                "warning",
                warning,
            ) not in session.get("_flashes", []):
                flash(warning, "warning")
            response = redirect(fitness_url)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.context_processor
    def fitness_context():
        return {"fitness_access": g.get("fitness_access")}
