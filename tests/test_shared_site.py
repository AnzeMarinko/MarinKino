import json
from unittest.mock import patch

import pytest

from site_access import (
    additional,
    destination,
    migrate,
)


def test_id_and_grants(tmp_path):
    p = tmp_path / "accounts"
    p.write_text('{"ana": {"health": 1}}')
    migrate(p)
    before = p.read_bytes()
    users = json.loads(before)
    assert additional(users["ana"])
    users["new"] = users.pop("ana")
    users["ana"] = {}
    p.write_text(json.dumps(users))
    migrate(p)
    updated = json.loads(p.read_bytes())
    assert updated["new"]["site_id"] != updated["ana"]["site_id"]
    assert updated["new"]["site_id"] == users["new"]["site_id"]
    updated["new"]["grants"]["additional"] = False
    p.write_text(json.dumps(updated))
    migrate(p)
    assert json.loads(p.read_bytes()) == updated
    assert not additional(updated["new"])
    assert updated["new"]["health"] == 1
    assert (
        destination("/rodovnik/trees/1", updated["new"], True)
        == "/rodovnik/trees/1"
    )
    for url in (
        "//other.test",
        "/movies",
        "/rodovnik/../movies",
        "/rodovnik/%5c/evil",
    ):
        assert destination(url, updated["new"], True) == "/rodovnik/"
    assert destination("/rodovnik/trees/1", updated["new"], False) == "/blog"


def test_no_partial_migration(tmp_path):
    p = tmp_path / "u"
    p.write_text('{"ana":{}}')
    with (
        patch("site_access.atomic_write_json", side_effect=OSError),
        pytest.raises(OSError),
    ):
        migrate(p)
    assert p.read_text() == '{"ana":{}}'


def test_first_open_only_and_real_interval(tmp_path):
    from site_access import change_access, metadata

    p = tmp_path / "accounts"
    us = {"a": {"site_id": "1"}}
    assert not metadata(p)["open"]
    change_access(p, us, True, 10)
    us["b"] = {"site_id": "2"}
    change_access(p, us, False, 20)
    change_access(p, us, False, 30)
    change_access(p, us, True, 90)
    state = metadata(p)
    assert state["launch"] == ["1"]
    assert state["closures"] == [[20, 90, 3]]


def test_internal_session_is_private_and_grants_apply_immediately(
    tmp_path, monkeypatch
):
    import sys
    from types import SimpleNamespace

    from flask import Flask

    import site_web as web
    from site_access import identity

    app = Flask(__name__)
    app.secret_key = "test-key"
    accounts = {"x": identity()}
    monkeypatch.setitem(
        sys.modules,
        "utils",
        SimpleNamespace(users=accounts, users_file=tmp_path / "users"),
    )
    monkeypatch.setenv("RODOVNIK_SERVICE_TOKEN", "s" * 40)
    monkeypatch.setattr(
        web,
        "current_user",
        SimpleNamespace(is_authenticated=True, id="x", is_admin=False),
    )
    web.install(app, SimpleNamespace(exempt=lambda x: None), accounts)
    app.add_url_rule("/film", view_func=lambda: "film")
    client = app.test_client()
    assert client.get("/film").status_code == 403
    assert client.get("/_internal/rodovnik/accounts").status_code == 403
    headers = {"X-Rodovnik-Service": "s" * 40}
    assert (
        client.get("/_internal/rodovnik/session", headers=headers).status_code
        == 403
    )
    from site_access import change_access, metadata, state_path

    path = tmp_path / "users"
    state_path(path).write_text(json.dumps(dict(metadata(path), trial_uid=accounts["x"]["site_id"])))
    session = client.get("/_internal/rodovnik/session", headers=headers).json
    assert session["admin"] is False
    directory = client.get("/_internal/rodovnik/accounts", headers=headers).json
    assert not directory["open"] and directory["accounts"][0]["trial"]
    assert client.get("/film").status_code == 403
    original = accounts["x"]
    for row in (identity(), dict(original, suspended=True), dict(original, grants={"rodovnik": False, "additional": False})):
        accounts["x"] = row
        assert client.get("/_internal/rodovnik/session", headers=headers).status_code == 403
    accounts["x"] = original
    change_access(tmp_path / "users", accounts, True, 12)
    from profile_icons import COLORS, ICONS

    accounts["x"].update(display_name="Ana", profile_icon="anchor", profile_color="orange")
    session = client.get("/_internal/rodovnik/session", headers=headers).json
    assert session["appearance"] == {
        "display_name": "Ana",
        "icon": ICONS["anchor"][1],
        "color": COLORS["orange"][1],
    }
    directory = client.get(
        "/_internal/rodovnik/accounts", headers=headers
    ).json
    assert "appearance" not in directory["accounts"][0]
    assert (
        client.get("/_internal/rodovnik/session", headers=headers).json["uid"]
        == accounts["x"]["site_id"]
    )
    accounts["x"]["grants"]["additional"] = True
    assert client.get("/film").status_code == 200
    accounts["x"]["grants"]["rodovnik"] = False
    assert client.get("/film").status_code == 200
    assert client.get(
        "/_internal/rodovnik/session", headers=headers
    ).status_code == 403
    directory = client.get(
        "/_internal/rodovnik/accounts", headers=headers
    ).json
    assert not directory["accounts"][0]["active"]
    assert destination("/rodovnik/", accounts["x"], True) == "/"
    accounts["x"]["grants"]["additional"] = False
    assert destination("/rodovnik/", accounts["x"], True) == "/blog"


def test_no_clock_for_uncertain_or_rejected_mail(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    import site_lifecycle as lifecycle
    from site_access import change_access, identity

    users = {"a": identity()}
    p = tmp_path / "u"
    change_access(p, users, True, 10)
    fake = SimpleNamespace(
        users=users,
        users_file=p,
        save_users=lambda: None,
        device_sessions=None,
    )
    monkeypatch.setitem(sys.modules, "blueprints.auth_bp", fake)
    for result in ("queued", "failed", "uncertain", "accepted"):
        users["a"].pop("closure", None)
        monkeypatch.setattr(lifecycle, "notice", lambda *a: result)
        lifecycle.advance(
            "a", "start", "approved", lambda *a: {"impact": "approved"}
        )
        c = users["a"]["closure"]
        if result == "accepted":
            assert c["state"] == "active"
            old = c["deadline"]
            change_access(p, users, False, 15)
            change_access(p, users, True, 25)
            for _ in range(2):
                lifecycle.advance("a", "tick", None, lambda *a: {"ok": True})
            assert c["deadline"] == old + 10
        else:
            assert "deadline" not in c


@pytest.fixture
def lifecycle(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    import site_lifecycle as life
    from site_access import identity

    store = tmp_path / "users"
    row = identity()
    auth = SimpleNamespace(
        users={"ana": row},
        users_file=store,
        save_users=Mock(),
        device_sessions=Mock(),
    )
    monkeypatch.setitem(sys.modules, "blueprints.auth_bp", auth)
    monkeypatch.setattr(life, "notice", Mock(return_value="accepted"))
    monkeypatch.setattr(life.time, "time", lambda: 100)
    monkeypatch.setattr(
        life,
        "metadata",
        lambda _: dict(open=True, version=2, closures=[[20, 90, 2]]),
    )
    row["closure"] = dict(
        id="window", version=1, impact="first", state="active", deadline=150
    )
    return life, auth, row


def test_reverse_is_durable_during_extension(lifecycle):
    from unittest.mock import Mock

    life, auth, row = lifecycle
    call = Mock(side_effect=[None, {"active": True}, {"conflicts": []}])
    life.advance("ana", "reverse", None, call)
    assert row["closure"]["reverse"] == 100
    life.advance("ana", "tick", None, call)
    assert [a.args[0] for a in call.call_args_list] == [
        "closure/extend",
        "closure/extend",
        "closure/cancel",
    ]
    assert "closure" not in row


def test_rejection_differs_from_timeout(lifecycle):
    from unittest.mock import Mock

    from site_access import blocked

    life, _, row = lifecycle
    row["closure"].update(state="starting", requested=True)
    call = Mock(side_effect=[None, {"rejected": True}])
    life.advance("ana", "tick", None, call)
    assert blocked(row)
    life.advance("ana", "tick", None, call)
    assert not blocked(row) and row["closure"] == {
        "state": "review",
        "id": "window",
    }


def test_expiry_reserves_legacy_name(lifecycle):
    from site_access import reserved

    life, auth, row = lifecycle
    row["closure"].update(state="expiring")
    life.advance("ana", "tick", None, lambda *_: {"expired": True})
    assert not auth.users and reserved(auth.users_file, "Ana")
    assert not reserved(auth.users_file, "anas")


def test_restricted_email_link():
    from site_access import identity

    path = "/account/email/confirm/" + "a" * 43
    for opened in (True, False):
        assert destination(path, identity(), opened) == path
        assert (
            destination(path + "/../film", identity(), opened)
            != path + "/../film"
        )


def test_mail_hold_keeps_one_job(tmp_path, monkeypatch):
    import background_jobs as bg

    monkeypatch.setattr(bg.time, "time", lambda: 50)
    queue = bg.JobStore(tmp_path / "jobs.db")
    job = queue.enqueue("rodovnik", {"test": True})

    def delayed(_):
        raise bg.HoldDelivery

    queue.run_once({"rodovnik": delayed})
    assert queue.get(job["id"])["state"] == "pending"
    assert not queue.claim()
    monkeypatch.setattr(bg.time, "time", lambda: 111)
    assert queue.claim()["id"] == job["id"]


def test_held_mail_reserves_capacity_and_expires(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    import background_jobs as bg
    import site_lifecycle as life

    monkeypatch.setattr(bg, "MAX_QUEUED_JOBS", 4)
    queue = bg.JobStore(tmp_path / "jobs.db")
    for _ in range(3):
        queue.enqueue("rodovnik", {"critical": False})
    with pytest.raises(bg.QueueFull):
        queue.enqueue("rodovnik", {"critical": False})
    assert queue.enqueue("mail", {})["state"] == "pending"
    row = dict(suspended=True, site_id="test", emails=["x@example.test"])
    monkeypatch.setitem(
        sys.modules,
        "utils",
        SimpleNamespace(users={"x": row}, users_file=tmp_path / "accounts"),
    )
    monkeypatch.setitem(
        sys.modules, "mail_jobs", SimpleNamespace(_deliver=None)
    )
    with pytest.raises(ValueError, match="Expired notice"):
        life.deliver(
            dict(
                created_at=0, payload=dict(uid="test", critical=False, body={})
            )
        )


@pytest.mark.parametrize("state", ["failed", "review", "uncertain"])
def test_failed_closure_can_be_dismissed(lifecycle, state):
    from site_access import closing

    life, auth, row = lifecycle
    row["closure"] = dict(state=state, id="old")
    assert not closing(row)
    with pytest.raises(ValueError):
        life.advance("ana", "dismiss", "wrong", None)
    life.advance("ana", "dismiss", "old", None)
    assert "closure" not in row and auth.save_users.called


def test_reminders_check_current_window_and_refresh_text(
    tmp_path, monkeypatch
):
    import sys
    from types import SimpleNamespace

    import site_lifecycle as life
    from background_jobs import HoldDelivery

    state = dict(open=False, version=2)
    c = dict(id="id", state="active", deadline=2_000_000_000, version=1)
    row = dict(site_id="x", emails=["ana@example.test"], closure=c)
    monkeypatch.setattr(life, "metadata", lambda p: state)
    monkeypatch.setattr(life.time, "time", lambda: 1_999_999_900)
    monkeypatch.setitem(
        sys.modules,
        "utils",
        SimpleNamespace(users={"x": row}, users_file=tmp_path / "users"),
    )
    monkeypatch.setitem(
        sys.modules, "mail_jobs", SimpleNamespace(_deliver=None)
    )
    monkeypatch.setenv("SITE_MAIL_MODE", "fixture")
    monkeypatch.setenv("SITE_ISOLATED", "1")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")
    body = dict(subject="test", kind="reminder", requires="id", text="old")
    job = dict(
        id="1",
        created_at=1_999_999_890,
        payload=dict(uid="x", body=body, critical=True),
    )
    with pytest.raises(HoldDelivery):
        life.deliver(job)
    state["open"] = True
    with pytest.raises(HoldDelivery):
        life.deliver(job)
    c["version"] = 2
    life.deliver(job)
    message = json.loads((tmp_path / "isolated-mail/1.json").read_text())
    assert message["text"] == life.notice_text(c, "reminder")
    c["reverse"] = 1_999_999_890
    with pytest.raises(ValueError):
        life.deliver(job)


def test_feedback_only_reaches_current_admin(tmp_path, monkeypatch):
    import sys
    import time
    from types import SimpleNamespace

    import site_lifecycle as life
    import site_web

    row = dict(site_id="x", emails=["admin@example.test"], is_admin=True)
    monkeypatch.setitem(
        sys.modules, "utils",
        SimpleNamespace(users={"x": row}, users_file=tmp_path / "users"),
    )
    monkeypatch.setitem(sys.modules, "mail_jobs", SimpleNamespace(_deliver=None))
    monkeypatch.setattr(site_web, "call", lambda *args: {"eligible": True})
    monkeypatch.setenv("SITE_MAIL_MODE", "fixture")
    monkeypatch.setenv("SITE_ISOLATED", "1")
    body = dict(subject="Rodovnik", kind="feedback", text="Ana · Test", key="abc")
    job = dict(
        id="feedback",
        created_at=time.time(),
        payload=dict(uid="x", body=body, critical=False),
    )
    life.deliver(job)
    mail = json.loads((tmp_path / "isolated-mail/feedback.json").read_text())
    assert mail["to"] == "admin@example.test" and mail["text"] == body["text"]
    row["is_admin"] = False
    with pytest.raises(ValueError, match="revoked"):
        life.deliver(job)


def test_recent_rodovnik_confirmation_stays_on_one_device(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    from flask import Flask, session
    import site_web as web

    app = Flask(__name__)
    app.secret_key = "isolated"
    app.config["LOGIN_DISABLED"] = True
    redis = Mock()
    monkeypatch.setitem(sys.modules, "blueprints.auth_bp", SimpleNamespace(
        users={"a": {}}, users_file=tmp_path / "users", redis_client=redis))
    monkeypatch.setattr(web, "current_user", SimpleNamespace(
        is_authenticated=True, id="a", get_id=lambda: "a"))
    monkeypatch.setattr(web, "metadata", lambda path: {"open": True})
    monkeypatch.setattr(web, "verify_password", Mock())
    with app.test_request_context("/rodovnik-confirm?intent="+"a"*64, method="POST"):
        session["device_id"] = "phone"
        assert web.confirm().status_code == 303
        key = redis.set.call_args.args[0]
        redis.set.assert_called_once_with(key, "1", ex=600)
        redis.get.side_effect = lambda candidate: candidate == key
    with app.test_request_context("/confirmed?intent="+"b"*64):
        session["device_id"] = "phone"
        assert web.confirmed() == {"confirmed": True}
        session["device_id"] = "laptop"
        assert web.confirmed() == {"confirmed": False}
    intent = "a" * 64
    with app.test_request_context(
        "/rodovnik-confirm?exception=1&intent=" + intent, method="POST"
    ):
        session["device_id"] = "phone"
        assert web.confirm().status_code == 303
        special = redis.set.call_args.args[0]
        assert special != key
        proofs = {special: "1"}
        redis.getdel.side_effect = lambda candidate: proofs.pop(candidate, None)
    with app.test_request_context("/confirmed?exception=1&intent=" + "b" * 64):
        session["device_id"] = "phone"
        assert web.confirmed() == {"exception": False}
    with app.test_request_context("/confirmed?exception=1&intent=" + intent):
        session["device_id"] = "laptop"
        assert web.confirmed() == {"exception": False}
        session["device_id"] = "phone"
        assert web.confirmed() == {"exception": True}
        assert web.confirmed() == {"exception": False}


@pytest.mark.parametrize("kino", [True, False])
@pytest.mark.parametrize("trees", [True, False])
def test_save_independent_grants(tmp_path, monkeypatch, kino, trees):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    from flask import Flask

    import site_web as web
    from site_access import identity

    app = Flask(__name__)
    row = identity(restricted=kino, rodovnik=not trees)
    auth = SimpleNamespace(
        users={"ana": row},
        users_file=tmp_path / "users",
        device_sessions=None,
        save_users=Mock(),
    )
    monkeypatch.setitem(sys.modules, "blueprints.auth_bp", auth)
    monkeypatch.setattr(web, "current_user", SimpleNamespace(is_admin=True))
    data = dict(action="grants", uid=row["site_id"], access_form="1")
    if kino:
        data["additional"] = "on"
    if trees:
        data["rodovnik"] = "on"
    with app.test_request_context("/admin/rodovnik", method="POST", data=data):
        assert web.panel.__wrapped__().status_code == 303
    auth.save_users.assert_called_once()
    assert row["grants"] == dict(additional=kino, rodovnik=trees)
    assert destination("/rodovnik/", row, False) != "/rodovnik/"


@pytest.mark.parametrize("granted", [True, False])
def test_opening_mail_uses_current_grant(tmp_path, monkeypatch, granted):
    import sys
    import time
    from types import SimpleNamespace

    import site_lifecycle as life
    import site_web

    row = dict(site_id="x", emails=["reader@example.test"], is_admin=True)
    monkeypatch.setitem(
        sys.modules,
        "utils",
        SimpleNamespace(users={"x": row}, users_file=tmp_path / "users"),
    )
    monkeypatch.setitem(
        sys.modules, "mail_jobs", SimpleNamespace(_deliver=None)
    )
    monkeypatch.setattr(site_web, "call", lambda *args: {"eligible": True})
    monkeypatch.setenv("SITE_MAIL_MODE", "fixture")
    monkeypatch.setenv("SITE_ISOLATED", "1")
    body = dict(
        subject="Rodovnik",
        key="launch-x",
        text="Tree",
        html="<p>Tree</p>",
        with_marinkino=dict(text="Both", html="<p>Both</p>"),
    )
    job = dict(
        id="opening",
        created_at=time.time(),
        payload=dict(uid="x", body=body, critical=False),
    )
    row["grants"] = {"additional": granted, "rodovnik": True}
    life.deliver(job)
    mail = json.loads((tmp_path / "isolated-mail/opening.json").read_text())
    expected = body["with_marinkino"] if granted else body
    assert (mail["text"], mail["html"]) == (expected["text"], expected["html"])
