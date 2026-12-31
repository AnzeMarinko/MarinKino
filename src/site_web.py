"""One private service boundary for the genealogy application."""

import hashlib
import hmac
import os
import re
import time

import requests
from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
)
from flask_login import current_user, login_required
from werkzeug.security import check_password_hash

from admin_log_reader import genealogy_backups
from security_storage import locked_path, read_json
from site_access import (
    additional,
    blocked,
    change_access,
    closing,
    destination,
    genealogy_access,
    in_audience,
    trial_member,
    metadata,
    profile,
    validate,
)
from site_lifecycle import advance, dispatch

site = Blueprint("site", __name__)
internal = Blueprint(
    "site_internal", __name__, url_prefix="/_internal/rodovnik"
)


JOB_LABELS = {
    "import_preview": "Pregled datoteke za uvoz",
    "import_commit": "Uvoz v drevo",
    "import_media": "Uvoz gradiva",
    "export_download": "Izvoz drevesa",
    "export_preview": "Predogled izvoza",
    "tree_backup": "Varnostna kopija",
    "restore_preview": "Pregled varnostne kopije",
    "restore_tree": "Obnovitev drevesa",
    "merge_apply": "Združevanje dreves",
    "merge_start": "Primerjava dreves",
    "merge_import_start": "Pregled datoteke za združevanje",
    "merge_backup": "Varnostna kopija pred združevanjem",
    "media_reduce": "Zmanjšanje fotografije",
    "media_upload": "Nalaganje datoteke",
    "reading_action": "Branje rokopisa",
}


def call(path, body=None):
    try:
        r = requests.request(
            "GET" if body is None else "POST",
            os.environ["RODOVNIK_URL"].rstrip("/") + "/_internal/" + path,
            json=body,
            headers={
                "X-Rodovnik-Service": os.environ["RODOVNIK_SERVICE_TOKEN"]
            },
            allow_redirects=False,
            timeout=2,
        )
        if r.status_code == 409 and path.startswith("closure/"):
            return {"rejected": True}
        if r.status_code == 200:
            return r.json()
    except requests.RequestException:
        pass
    return None


def after_login(name, row, path):
    target = request.args.get("next", "")
    state = metadata(path)
    if row.get("must_change_password"):
        session["site_next"] = destination(target, row, in_audience(row, state))
        return
    if (
        row["site_id"] in state.get("launch", [])
        and genealogy_access(row, state["open"])
        and state["open"]
        and not row.get("launch_seen")
    ):
        from blueprints.auth_bp import save_users

        if call("launch", dict(uid=row["site_id"])):
            row["launch_seen"] = True
            save_users()
            flash(
                "Rodovnik je odprt! Razišči svoje korenine "
                "ali povabi sorodnike.",
                "info",
            )
    if target.startswith("/rodovnik/") or not additional(row):
        return redirect(destination(target, row, in_audience(row, state)))


def never_preview():
    return session.get("view_as") not in {"restricted", "anonymous", "user"}


def allowed(row, state):
    if g.get("as_guest"):
        return False
    if row.get("is_admin") and not never_preview():
        return state["open"] and not blocked(row)
    return genealogy_access(row, in_audience(row, state))


@internal.before_request
def trusted():
    if not hmac.compare_digest(
        request.headers.get("X-Rodovnik-Service", "").encode(),
        os.environ["RODOVNIK_SERVICE_TOKEN"].encode(),
    ):
        abort(403)


def directory_profile(name, row, state):
    member = profile(name, row)
    member["trial"] = trial_member(row, state)
    # Workers and invitations use active eligibility, not just login status.
    member["active"] = member["active"] and (
        member["admin"] or member["rodovnik"]
    )
    return member


@internal.get("/accounts")
def accounts():
    from utils import users, users_file

    with locked_path(users_file):
        state = metadata(users_file)
        return {
            k: state[k] for k in ("open", "opened", "restricted_since")
        } | {
            "accounts": [
                directory_profile(name, row, state) for name, row in users.items()
            ],
            "closed_intervals": [
                [start, end]
                for start, end, _ in state.get("closures", [])
                if end - start > 3600
            ],
        }


@internal.get("/session")
def resolve():
    from utils import users, users_file

    if not current_user.is_authenticated:
        return {}, 401
    row = users[current_user.id]
    if (
        not never_preview()
        or not allowed(row, metadata(users_file))
        or row.get("must_set_password")
    ):
        return {}, 403
    from profile_icons import COLORS, ICONS

    return profile(current_user.id, row) | {
        "appearance": {
            "display_name": row.get("display_name") or current_user.id,
            "icon": ICONS.get(row.get("profile_icon"), ICONS["person"])[1],
            "color": COLORS.get(row.get("profile_color"), COLORS["teal"])[1],
        }
    }


@internal.post("/mail")
def mail():
    from utils import users, users_file

    body = request.get_json()
    with locked_path(users_file):
        row = next(
            (x for x in users.values() if x["site_id"] == body["uid"]), None
        )
        if (
            not row
            or not allowed(row, metadata(users_file))
            or closing(row)
            or row.get("suspended")
        ):
            return dict(status="held")
        return dict(status=dispatch(row, body))


def proof(intent):
    """Scope recent password verification to this signed-in account and device."""
    if not re.fullmatch("[a-f0-9]{64}", intent):
        abort(400)
    # Exceptional reads must never reuse the ordinary ten-minute proof.
    scope = intent if request.args.get("exception") == "1" else ""
    return (
        "rodovnik:proof:"
        + hashlib.sha256(
            (
                current_user.get_id()
                + "|"
                + session["device_id"]
                + ("|" + scope if scope else "")
            ).encode()
        ).hexdigest()
    )


def verify_password():
    from blueprints.auth_bp import auth_rate_limited, users

    if auth_rate_limited(
        current_user.id, "reconfirm"
    ) or not check_password_hash(
        users[current_user.id]["password_hash"],
        request.form.get("password", "")[:257],
    ):
        abort(403)


@site.route("/rodovnik-confirm", methods=["GET", "POST"])
@login_required
def confirm():
    from blueprints.auth_bp import redis_client, users, users_file

    row = users[current_user.id]
    if not never_preview() or not allowed(row, metadata(users_file)):
        abort(403)
    key = proof(request.args.get("intent", ""))
    if request.method == "POST":
        verify_password()
        redis_client.set(key, "1", ex=600)
        return redirect(destination(request.args.get("next"), row, True), 303)
    return render_template("site_confirm.html")


@internal.get("/confirmed")
def confirmed():
    from blueprints.auth_bp import redis_client

    if not current_user.is_authenticated or not never_preview():
        return {}, 403
    if request.args.get("exception") == "1":
        key = proof(request.args.get("intent", ""))
        return dict(exception=bool(redis_client.getdel(key)))
    return dict(
        confirmed=bool(
            redis_client.get(proof(request.args.get("intent", "")))
        )
    )


@site.post("/account/devices/revoke")
@login_required
def revoke():
    from blueprints.auth_bp import device_sessions

    if not never_preview():
        abort(403)
    device_sessions.revoke_others(current_user.id, session["device_id"])
    flash("Druge naprave so odjavljene.", "info")
    return redirect("/account/settings", 303)


@site.route("/admin/rodovnik", methods=["GET", "POST"])
@login_required
def panel():
    from blueprints.auth_bp import (
        device_sessions,
        save_users,
        users,
        users_file,
    )

    if not current_user.is_admin or not never_preview():
        abort(403)
    impact = None
    focus = None
    if request.method == "POST":
        action = request.form["action"]
        with locked_path(users_file):
            if action == "audience":
                verify_password()
                if int(request.form["version"]) != metadata(users_file)[
                    "version"
                ] or request.form["audience"] not in ("admin", "all"):
                    abort(409)
                change_access(
                    users_file,
                    users,
                    request.form["audience"] == "all",
                    int(time.time()),
                )
            elif action in {"pause", "resume", "cancel"}:
                if not call(
                    "queue", dict(action=action, id=request.form.get("job"))
                ):
                    abort(503)
            else:
                focus = next(
                    (
                        n
                        for n, row in users.items()
                        if row["site_id"] == request.form["uid"]
                    ),
                    None,
                )
                if not focus or users[focus].get("is_admin"):
                    abort(403)
                row = users[focus]
                if action == "preview":
                    impact = call("closure/preview", dict(uid=row["site_id"]))
                    if not impact:
                        abort(503)
                elif action in {"start", "reverse"}:
                    verify_password()
                    if (
                        os.getenv("CLOSURES_ENABLED") != "1"
                        or not metadata(users_file)["open"]
                    ):
                        abort(403)
                    if action == "reverse" and not request.form.get("impact"):
                        abort(409)
                    try:
                        result = advance(
                            focus, action, request.form.get("impact"), call
                        )
                    except ValueError:
                        abort(409)
                    if result.get("rejected"):
                        abort(409)
                    if action == "reverse" and row.get("closure"):
                        flash(
                            "Preklic čaka na potrditev.",
                            "info",
                        )
                    if result.get("conflicts"):
                        flash(
                            "Za solastništvo je potrebno novo soglasje.",
                            "info",
                        )
                elif action == "dismiss":
                    verify_password()
                    try:
                        advance(
                            focus, action, request.form.get("window"), call
                        )
                    except ValueError:
                        abort(409)
                elif action == "grants" and not closing(row):
                    row["grants"]["additional"] = "additional" in request.form
                    if "access_form" in request.form:
                        row["grants"]["rodovnik"] = "rodovnik" in request.form
                    row["suspended"] = "suspended" in request.form
                    if row["suspended"]:
                        device_sessions.revoke_all(focus)
                    save_users()
                else:
                    abort(400)
            if impact is None:
                return redirect(request.path, 303)
    operations = call("operations")
    health = None
    if path := os.getenv("SITE_HEALTH_FILE"):
        try:
            health = read_json(path, None)
            if not health or not 0 <= time.time() - health["stamp"] < 900:
                health = None
        except (OSError, ValueError, TypeError, KeyError):
            health = None
    return render_template(
        "site_admin.html",
        state=metadata(users_file),
        members=[
            profile(n, r)
            | {
                "closure": r.get("closure", {}).get("state"),
                "window": r.get("closure", {}).get("id", "review"),
            }
            for n, r in users.items()
        ],
        operations=operations,
        job_labels=JOB_LABELS,
        backups=genealogy_backups(),
        health=health,
        impact=impact,
        focus=focus,
        can_close=os.getenv("CLOSURES_ENABLED") == "1",
    )


def install(app, csrf, users):
    from utils import users_file

    validate(users)
    if len(os.environ["RODOVNIK_SERVICE_TOKEN"]) < 32:
        raise RuntimeError("Missing service configuration")
    csrf.exempt(internal)
    app.register_blueprint(internal)
    app.register_blueprint(site)

    @app.before_request
    def grants():
        if not current_user.is_authenticated:
            return
        row = users[current_user.id]
        g.as_guest = session.get("view_as") == "anonymous"
        g.restricted = (
            not additional(row) or session.get("view_as") == "restricted"
        )
        if not g.restricted:
            return
        if request.endpoint == "home":
            return redirect(
                destination("", row, in_audience(row, metadata(users_file)))
                if not additional(row)
                else "/blog"
            )
        if request.endpoint in {
            "static",
            "misc.weather",
            "misc.weather_current_location",
            "misc.pod_krinko",
            "misc.pod_krinko_new_words",
            "misc.pod_krinko_limit",
            "auth.login",
            "auth.logout",
            "auth.welcome",
            "auth.reset_password",
            "auth.forgot_password",
            "auth.account_settings",
            "auth.change_password",
            "auth.change_email",
            "auth.confirm_email",
            "admin.clear_view_as",
            "site.confirm",
            "site.revoke",
            "csrf_token",
            "app_version",
            "healthz",
        } or request.blueprint in {"blog", "site_internal", "seo"}:
            return
        return "Dostop ni dovoljen.", 403

    @app.context_processor
    def website_links():
        visible = False
        count = None
        if current_user.is_authenticated:
            row = users[current_user.id]
            visible = allowed(row, metadata(users_file))
            if visible and never_preview():
                count = (call("unread?uid=" + row["site_id"]) or {}).get(
                    "count"
                )
        return dict(site_enabled=True, site_visible=visible, unread=count)

    @app.after_request
    def private(response):
        if (
            request.blueprint == "site_internal"
            or current_user.is_authenticated
        ):
            response.headers["Cache-Control"] = "private, no-store"
        return response
