"""Reconcile website transitions using stable delivery and operation IDs."""

import hashlib
import os
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import current_app

from security_storage import atomic_write_json, locked_path, read_json
from site_access import (
    INACTIVE_CLOSURES,
    additional,
    closing,
    genealogy_access,
    in_audience,
    metadata,
    reserve_name,
    state_path,
)

DAY = 86400


def dispatch(row, message, critical=False):
    from utils import users_file

    key = hashlib.sha256(
        (row["site_id"] + "|" + message["key"]).encode()
    ).hexdigest()
    jobs = current_app.extensions["jobs"]
    journal = state_path(users_file).with_name("rodovnik-mail.json")
    with locked_path(journal):
        records = read_json(journal, {})
        if key in records:
            job = jobs.get(records[key])
            if not job:
                return "uncertain"
        else:
            payload = dict(uid=row["site_id"], critical=critical, body=message)
            job = jobs.enqueue("rodovnik", payload, dedupe_key="site:" + key)
            records[key] = job["id"]
            atomic_write_json(journal, records)
        return {
            "pending": "queued",
            "running": "queued",
            "done": "accepted",
        }.get(job["state"], job["state"])


def deliver(job):
    from background_jobs import HoldDelivery
    from mail_jobs import _deliver
    from site_web import call
    from utils import users, users_file

    payload = job["payload"]
    body = payload["body"]
    with locked_path(users_file):
        row = next(
            (x for x in users.values() if x["site_id"] == payload["uid"]), None
        )
        if not row or not row.get("emails"):
            raise ValueError("No current recipient")
        if time.time() - job["created_at"] > 7 * DAY:
            raise ValueError("Expired notice")
        if row.get("suspended"):
            raise HoldDelivery
        if body.get("kind") == "feedback" and not row.get("is_admin"):
            raise ValueError("Administrator access revoked")
        if not payload["critical"]:
            if closing(row) or not genealogy_access(
                row, in_audience(row, metadata(users_file))
            ):
                raise HoldDelivery
            check = call("eligible", dict(uid=row["site_id"], key=body["key"]))
            if check is None:
                raise HoldDelivery
            if not check.get("eligible"):
                raise ValueError("Expired notice")
        elif (
            body.get("requires")
            and row.get("closure", {}).get("id") != body["requires"]
        ):
            raise ValueError("Obsolete closure")
        elif body.get("kind") == "reminder":
            c = row["closure"]
            if c.get("reverse") or c["state"] in {"expiring", "cancelling"}:
                raise ValueError("Obsolete reminder")
            state = metadata(users_file)
            if (
                not state["open"]
                or c["version"] != state["version"]
                or c["state"] == "extending"
            ):
                raise HoldDelivery
            if c["state"] != "active" or time.time() >= c["deadline"]:
                raise ValueError("Expired reminder")
            body = dict(body, text=notice_text(c, "reminder"))
        address = row["emails"][0]
        # Grants can change while the opening invitation waits in the queue.
        copy = body.get("with_marinkino") if additional(row) else None
        content = copy or body
    message = dict(
        to=address,
        subject=body["subject"],
        text=content["text"],
        html=content.get("html", ""),
        rodovnik=True,
        illustration=bool(body.get("illustration")),
    )
    if (
        os.getenv("SITE_MAIL_MODE") == "smtp"
        and os.getenv("SITE_ISOLATED") != "1"
    ):
        _deliver(message)
    elif (
        os.getenv("SITE_MAIL_MODE") == "fixture"
        and os.getenv("SITE_ISOLATED") == "1"
        and address.endswith(".test")
    ):
        from pathlib import Path

        target = Path(users_file).with_name("isolated-mail")
        target.mkdir(exist_ok=True, mode=0o700)
        atomic_write_json(target / (job["id"] + ".json"), message)
    else:
        raise ValueError("SMTP disabled for isolated testing")


def notice_text(c, kind):
    text = {
        "initial": "Začet je postopek izbrisa računa. "
        "Za izvoz imaš 30 dni od prejema tega obvestila.",
        "reverse": "Izbris računa je preklican.",
        "reminder": "Približuje se izbris računa.",
    }[kind]
    deadline = c.get("deadline")
    if kind != "reverse":
        if deadline:
            text += (
                " Rok za izvoz je "
                + datetime.fromtimestamp(
                    deadline, ZoneInfo("Europe/Ljubljana")
                ).strftime("%d. %m. %Y ob %H.%M")
                + "."
            )
        text += (
            " V Rodovniku izberi Kopije in prenesi ZIP "
            "za nadaljevanje v namizni različici. "
            + os.environ["PUBLIC_BASE_URL"].rstrip("/")
            + "/rodovnik/"
        )
    return text


def notice(row, c, kind):
    text = notice_text(c, kind)
    return dispatch(
        row,
        dict(
            key=c["id"] + kind + str(c.get("stage", "")),
            subject="Rodovnik · tvoj račun",
            text=text,
            kind=kind,
            requires=None if kind == "reverse" else c["id"],
        ),
        True,
    )


def advance(name, action, impact, call):
    from blueprints.auth_bp import (
        device_sessions,
        save_users,
        users,
        users_file,
    )

    now = int(time.time())
    row = users[name]
    uid = row["site_id"]
    state = metadata(users_file)
    c = row.get("closure")
    if action == "dismiss":
        if (
            not c
            or c["state"] not in INACTIVE_CLOSURES
            or impact != c.get("id", "review")
        ):
            raise ValueError("No matching inactive window")
        del row["closure"]
        save_users()
        return {}
    if action == "reverse":
        if not c or c["state"] not in {"active", "extending", "cancelling"}:
            raise ValueError("No current window")
        if impact and impact != c["id"]:
            raise ValueError("Window changed")
        if (
            now >= c["deadline"]
            and c["version"] == state["version"]
            and not c.get("reverse")
        ):
            raise ValueError("Expired")
        c.setdefault("reverse", now)
        save_users()
    if action == "start":
        preview = call("closure/preview", {"uid": uid}) or {}
        if (
            (c and c["state"] not in {"review", "failed", "uncertain"})
            or row.get("suspended")
            or not state["open"]
            or not impact
            or preview.get("impact") != impact
            or preview.get("locked")
        ):
            raise ValueError("Review required")
        c = row["closure"] = dict(
            id=uuid.uuid4().hex,
            state="mail",
            impact=impact,
            version=state["version"],
        )
        save_users()
    if not c:
        return {}
    if c["state"] == "mail" and state["open"]:
        status = notice(row, c, "initial")
        if status == "accepted":
            c.update(
                deadline=now + 30 * DAY,
                state="starting",
                version=state["version"],
            )
        elif status in {"uncertain", "failed"}:
            c.update(state=status)
        save_users()
    if c["state"] == "active":
        for start, end, version in state.get("closures", []):
            if version > c["version"]:
                c.update(
                    deadline=c["deadline"] + end - start,
                    version=version,
                    state="extending",
                )
        if c["state"] == "active" and state["open"]:
            if c.get("reverse"):
                c["state"] = "cancelling"
            elif now >= c["deadline"]:
                c["state"] = "expiring"
            else:
                for days in (1, 7):
                    if c["deadline"] - now <= days * DAY:
                        if days not in c.get("sent", []):
                            c["stage"] = days
                            c["reminder"] = notice(row, c, "reminder")
                            if c["reminder"] != "queued":
                                c.setdefault("sent", []).append(days)
                        break
        save_users()
    command = {
        "starting": "start",
        "extending": "extend",
        "expiring": "expire",
        "cancelling": "cancel",
    }.get(c["state"])
    if command:
        if command == "start" and not c.get("requested"):
            fresh = call("closure/preview", {"uid": uid})
            if fresh is None:
                return {}
            if fresh.get("impact") != c["impact"] or fresh.get("locked"):
                key = c["id"]
                c.clear()
                c.update(state="review", id=key)
                save_users()
                return {}
            c["requested"] = True
            save_users()
        response = call(
            "closure/" + command,
            dict(
                uid=uid,
                key=c["id"],
                impact=c["impact"],
                deadline=c["deadline"],
                reverse=c.get("reverse"),
            ),
        )
        if response is None:
            return {}
        if response.get("rejected"):
            if command == "start":
                key = c["id"]
                c.clear()
                c.update(state="review", id=key)
            elif command == "cancel":
                c.pop("reverse", None)
                c.update(state="active", cancellation_rejected=True)
            else:
                c["needs_review"] = True
            save_users()
            return response
        if command == "expire":
            if response.get("expired") is not True:
                return {}
            reserve_name(users_file, name)
            device_sessions.revoke_all(name)
            del users[name]
        elif command == "cancel":
            notice(row, c, "reverse")
            del row["closure"]
        else:
            c["state"] = "active"
        save_users()
        if command == "extend" and c.get("reverse"):
            return advance(name, "tick", None, call)
        return response
    return {}


def schedule(app):
    import threading

    from blueprints.auth_bp import users, users_file
    from site_web import call

    def tick():
        with app.app_context():
            while True:
                try:
                    with locked_path(users_file):
                        state = metadata(users_file)
                        candidates = {
                            row["site_id"]
                            for row in users.values()
                            if not closing(row) and not row.get("suspended")
                        }
                        if os.getenv("CLOSURES_ENABLED") == "1":
                            for name in list(users):
                                if users[name].get("closure"):
                                    advance(name, "tick", None, call)
                    if state["open"]:
                        sent = set(state.get("invited", []))
                        for uid in (
                            set(state.get("launch", [])) & candidates - sent
                        ):
                            if call("launch", dict(uid=uid)):
                                with locked_path(users_file):
                                    current = metadata(users_file)
                                    current.setdefault("invited", []).append(
                                        uid
                                    )
                                    atomic_write_json(
                                        state_path(users_file), current
                                    )
                    from pathlib import Path

                    with locked_path(users_file):
                        failed = any(
                            r.get("closure", {}).get("state")
                            in {"uncertain", "failed", "review"}
                            or r.get("closure", {}).get("needs_review")
                            or r.get("closure", {}).get(
                                "cancellation_rejected"
                            )
                            or r.get("closure", {}).get("reminder")
                            in {"uncertain", "failed"}
                            for r in users.values()
                        )
                    atomic_write_json(
                        Path(users_file).with_name("rodovnik-monitor.json"),
                        {
                            "stamp": time.time(),
                            "critical": failed,
                            "web": bool(call("operations")),
                        },
                    )
                except Exception:
                    app.logger.error("Website lifecycle reconciliation failed")
                time.sleep(60)

    threading.Thread(
        target=tick, name="account-reconciliation", daemon=True
    ).start()
