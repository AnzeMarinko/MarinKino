"""Account preferences and email confirmations belong to their owner."""

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask_wtf.csrf import CSRFProtect
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from test_device_auth import PASSWORD, login
from test_device_auth import auth as auth_fixture

auth = auth_fixture


@pytest.fixture
def account(auth):
    auth.app.jinja_loader = ChoiceLoader(
        [
            DictLoader(
                {
                    "base.html": "{% block page_styles %}{% endblock %}"
                    "{{ get_flashed_messages()|join(' ') }}"
                    "{% block content %}{% endblock %}"
                }
            ),
            FileSystemLoader(
                Path(__file__).resolve().parents[1] / "src/templates"
            ),
        ]
    )
    auth.app.jinja_env.globals["csrf_token"] = lambda: "token"
    auth.module.WWW_DOMAIN = "site.example.test"
    auth.users["alice"]["emails"] = ["old@example.test", "extra@example.test"]
    auth.app.config["WTF_CSRF_ENABLED"] = False
    CSRFProtect(auth.app)
    from flask import render_template

    @auth.app.get("/profile-preview")
    def preview():
        stats = {"movies_duration": 0, "cartoons_duration": 0}
        return render_template("partials/navbar.html") + render_template(
            "index.html", stats=stats
        )

    client = auth.app.test_client()
    login(client)
    auth.client = client
    return auth


def test_settings_default_and_account_scoped_persistence(account):
    page = account.client.get("/account/settings")
    assert page.status_code == 200
    assert 'Uporabniško ime <strong class="account-username">alice</strong>' in page.text
    assert "23:00" in page.text and "05:00" in page.text
    assert 'action="/password/change"' in page.text
    assert 'action="/account/email"' in page.text
    for payload, expected in [
        (
            {"night_mode": "disabled"},
            {"enabled": False, "start": "23:00", "end": "05:00"},
        ),
        (
            {
                "night_mode": "custom",
                "night_start": "21:30",
                "night_end": "07:15",
            },
            {"enabled": True, "start": "21:30", "end": "07:15"},
        ),
        (
            {"night_mode": "default"},
            {"enabled": True, "start": "23:00", "end": "05:00"},
        ),
    ]:
        assert (
            account.client.post("/account/settings", data=payload).status_code
            == 302
        )
        assert account.users["alice"]["night_theme"] == expected
        assert "night_theme" not in account.users["bob"]
        other_device = account.app.test_client()
        login(other_device)
        with account.app.test_request_context():
            assert account.module.users["alice"]["night_theme"] == expected
        assert other_device.get("/account/settings").status_code == 200


@pytest.mark.parametrize(
    "start,end",
    [
        ("23:00", "23:00"),
        ("24:00", "05:00"),
        ("bad", "05:00"),
        ("0٢:00", "05:00"),
    ],
)
def test_invalid_schedule_is_not_saved(account, start, end):
    result = account.client.post(
        "/account/settings",
        data={
            "night_mode": "custom",
            "night_start": start,
            "night_end": end,
        },
    )
    assert result.status_code == 400
    assert "night_theme" not in account.users["alice"]


def request_email(account, **changes):
    data = {"email": "new@example.test", "current_password": PASSWORD}
    data.update(changes)
    return account.client.post("/account/email", data=data)


def confirmation_url(account):
    text = account.module.queue_mail.call_args.kwargs["text"]
    return text.split("https://site.example.test", 1)[1].split(".", 1)[0]


def test_email_requires_password_confirmation_and_one_time_token(account):
    request_email(account, current_password="incorrect")
    assert "pending_email" not in account.users["alice"]
    request_email(account)
    url = confirmation_url(account)
    user = account.users["alice"]
    assert user["emails"][0] == "old@example.test"
    assert (
        user["pending_email"]["token_hash"]
        == hashlib.sha256(url.rsplit("/", 1)[1].encode()).hexdigest()
    )
    assert account.client.get(url).status_code == 200
    assert user["emails"][0] == "old@example.test"
    bob = account.app.test_client()
    login(bob, "bob")
    assert bob.post(url).status_code == 302
    assert "pending_email" in user
    assert account.client.post(url).status_code == 302
    assert user["emails"] == ["new@example.test", "extra@example.test"]
    assert "pending_email" not in user
    assert account.client.post(url).status_code == 302
    assert user["emails"][0] == "new@example.test"


def test_expired_superseded_and_taken_email_tokens_are_rejected(account):
    request_email(account)
    old = confirmation_url(account)
    request_email(account, email="replacement@example.test")
    current = confirmation_url(account)
    account.client.post(old)
    assert account.users["alice"]["emails"][0] == "old@example.test"
    account.module.find_user_by_email.return_value = "bob"
    account.client.post(current)
    assert account.users["alice"]["emails"][0] == "old@example.test"
    account.module.find_user_by_email.return_value = None
    account.users["alice"]["pending_email"]["expiry"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    ).isoformat()
    account.client.post(current)
    assert account.users["alice"]["emails"][0] == "old@example.test"


def test_account_routes_require_login_and_csrf(account):
    guest = account.app.test_client()
    assert guest.get("/account/settings").status_code == 302
    assert guest.post("/account/email").status_code == 302
    assert guest.get("/account/email/confirm/token").status_code == 302
    account.app.config["WTF_CSRF_ENABLED"] = True
    assert (
        account.client.post(
            "/account/settings", data={"night_mode": "disabled"}
        ).status_code
        == 400
    )
    assert request_email(account).status_code == 400
    assert (
        account.client.post("/account/email/confirm/token").status_code == 400
    )


def test_confirmation_resumes_after_login_without_open_redirect(account):
    request_email(account)
    url = confirmation_url(account)
    guest = account.app.test_client()
    redirect = guest.get(url)
    assert redirect.status_code == 302
    result = guest.post(
        redirect.location,
        data={
            "username": "alice",
            "password": PASSWORD,
        },
    )
    assert result.location == url
    assert guest.get(result.location).status_code == 200
    external = account.app.test_client().post(
        "/login?next=https://outside.example/",
        data={
            "username": "alice",
            "password": PASSWORD,
        },
    )
    assert external.location == "/"


def test_invalid_email_and_throttled_requests_do_not_queue_mail(account):
    for value in (
        "invalid",
        "bad\r\n@example.test",
        "x" * 255 + "@example.test",
    ):
        request_email(account, email=value)
    assert not account.module.queue_mail.called
    assert "pending_email" not in account.users["alice"]
    account.module.auth_rate_limited.return_value = True
    assert request_email(account).status_code == 429
    assert not account.module.queue_mail.called


def test_password_change_invalidates_pending_email_confirmation(account):
    request_email(account)
    password = "Replacement-password-456!"
    account.client.post(
        "/password/change",
        data={
            "current_password": PASSWORD,
            "password": password,
            "password_confirm": password,
        },
    )
    assert "pending_email" not in account.users["alice"]


def test_old_address_receives_notice_only_after_confirmation(account):
    from urllib.parse import parse_qs, urlsplit

    from bs4 import BeautifulSoup

    request_email(account)
    url = confirmation_url(account)
    assert account.module.queue_mail.call_count == 1
    account.client.get(url)
    assert account.module.queue_mail.call_count == 1
    account.client.post(url)
    assert account.module.queue_mail.call_count == 2
    message = account.module.queue_mail.call_args.kwargs
    assert message["to"] == ["old@example.test"]
    for value in ("alice", "old@example.test", "new@example.test"):
        assert value in message["text"]
        assert value in message["html"]
    warning = "Če tega niste storili vi, čim prej obvestite skrbnika strani."
    assert warning in message["text"]
    assert warning in message["html"]
    document = BeautifulSoup(message["html"], "html.parser")
    link = document.find("a", string="Obvesti skrbnika strani")["href"]
    parsed = urlsplit(link)
    assert parsed.scheme == "mailto"
    assert parsed.path == "anze@anzemarinko.si"
    fields = parse_qs(parsed.query)
    assert "Nepooblaščena sprememba" in fields["subject"][0]
    for value in ("alice", "old@example.test", "new@example.test"):
        assert value in fields["body"][0]
    assert "\n" in fields["body"][0]
    assert link in message["text"]
    account.client.post(url)
    assert account.module.queue_mail.call_count == 2


def test_notice_queue_failure_keeps_old_address_and_confirmation(account):
    request_email(account)
    url = confirmation_url(account)
    account.module.queue_mail.side_effect = RuntimeError("Queue unavailable")
    with pytest.raises(RuntimeError, match="Queue unavailable"):
        account.client.post(url)
    assert account.users["alice"]["emails"][0] == "old@example.test"
    assert "pending_email" in account.users["alice"]
    account.module.queue_mail.side_effect = None
    assert account.client.post(url).status_code == 302
    assert account.users["alice"]["emails"][0] == "new@example.test"


def test_usage_lock_preferences_are_independent_and_persistent(account):
    page = account.client.get("/account/settings")
    assert 'id="usage-mode"' in page.text
    assert "Uporabi privzeti zaklep (00:00–05:00)" in page.text
    expected = [
        (
            {"usage_mode": "default"},
            {"enabled": True, "start": "00:00", "end": "05:00"},
        ),
        (
            {
                "usage_mode": "custom",
                "usage_start": "22:30",
                "usage_end": "07:15",
            },
            {"enabled": True, "start": "22:30", "end": "07:15"},
        ),
        (
            {"usage_mode": "disabled"},
            {"enabled": False, "start": "00:00", "end": "05:00"},
        ),
    ]
    for payload, preference in expected:
        result = account.client.post(
            "/account/settings",
            data={
                "settings_section": "usage_lock",
                **payload,
            },
        )
        assert result.status_code == 302
        assert account.users["alice"]["usage_lock"] == preference
        assert "night_theme" not in account.users["alice"]
        assert "usage_lock" not in account.users["bob"]
    invalid = account.client.post(
        "/account/settings",
        data={
            "settings_section": "usage_lock",
            "usage_mode": "custom",
            "usage_start": "22:00",
            "usage_end": "22:00",
        },
    )
    assert invalid.status_code == 400
    assert not account.users["alice"]["usage_lock"]["enabled"]


@pytest.mark.parametrize(
    "mode,start,end,baseline",
    [
        ("disabled", "00:00", "05:00", None),
        ("custom", "23:00", "04:00", ("23:00", "05:00")),
        ("custom", "01:00", "06:00", ("00:00", "06:00")),
        ("custom", "22:59", "05:00", ("22:59", "05:00")),
        ("custom", "00:00", "06:01", ("00:00", "06:01")),
        ("custom", "21:00", "08:00", ("21:00", "08:00")),
        ("custom", "01:00", "04:00", ("00:00", "05:00")),
        ("custom", "01:01", "08:00", None),
        ("custom", "21:00", "03:59", None),
        ("custom", "12:00", "13:00", None),
        ("custom", "05:00", "04:00", ("05:00", "05:00")),
        ("custom", "05:00", "05:00", ("05:00", "05:00")),
        ("custom", "00:00", "00:00", ("00:00", "00:00")),
    ],
)
def test_admin_night_lock_write_bounds(
    account, monkeypatch, mode, start, end, baseline
):
    import usage_lock

    monkeypatch.setattr(
        usage_lock,
        "device_local_now",
        lambda: datetime(2026, 10, 14, 12, tzinfo=timezone.utc),
    )
    account.users["alice"]["is_admin"] = True
    response = account.client.post(
        "/account/settings",
        data={
            "settings_section": "usage_lock",
            "usage_mode": mode,
            "usage_start": start,
            "usage_end": end,
        },
    )
    assert response.status_code == (302 if baseline else 400)
    if baseline:
        expected = {
            "enabled": True,
            "start": baseline[0],
            "end": baseline[1],
        }
        if baseline != (start, end):
            expected["temporary"] = {
                "enabled": True,
                "start": start,
                "end": end,
                "date": "2026-10-14",
            }
        assert account.users["alice"]["usage_lock"] == expected
        page = account.client.get("/account/settings")
        assert f'value="{start}"' in page.text
        assert f'value="{end}"' in page.text
        if "temporary" in expected:
            assert "Začasna omilitev velja za 2026-10-14" in page.text
    else:
        assert "usage_lock" not in account.users["alice"]


def test_admin_settings_restore_baseline_next_day_and_reset_clears_override(
    account, monkeypatch
):
    import usage_lock

    clock = [datetime(2026, 10, 14, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(usage_lock, "device_local_now", lambda: clock[0])
    account.users["alice"]["is_admin"] = True
    response = account.client.post(
        "/account/settings",
        data={
            "settings_section": "usage_lock",
            "usage_mode": "custom",
            "usage_start": "21:00",
            "usage_end": "04:00",
        },
    )
    assert response.status_code == 302
    assert "Začasna omilitev" in account.client.get("/account/settings").text
    clock[0] += timedelta(days=1)
    page = account.client.get("/account/settings")
    assert 'id="usage-start" name="usage_start" type="time" value="21:00"' in (
        page.text
    )
    assert 'id="usage-end" name="usage_end" type="time" value="05:00"' in (
        page.text
    )
    assert "Začasna omilitev" not in page.text
    response = account.client.post(
        "/account/settings",
        data={"settings_section": "usage_lock", "usage_mode": "default"},
    )
    assert response.status_code == 302
    assert account.users["alice"]["usage_lock"] == {
        "enabled": True,
        "start": "00:00",
        "end": "05:00",
    }


def test_profile_defaults_greetings_and_reset(account):
    page = account.client.get("/account/settings").text
    assert 'value="alice" placeholder="alice"' in page
    assert page.count('name="profile_icon"') == 60
    assert page.count('name="profile_color"') == 20
    payload = {
        "settings_section": "profile",
        "display_name": "  Živa & Ana  ",
        "profile_icon": "fox",
        "profile_color": "purple",
    }
    assert (
        account.client.post("/account/settings", data=payload).status_code
        == 302
    )
    assert "display_name" not in account.users["bob"]
    other = account.app.test_client()
    login(other)
    html = other.get("/profile-preview").text
    assert html.count("Živa &amp; Ana") == 2
    assert html.count(account.module.ICONS["fox"][1]) == 2
    assert html.count(account.module.COLORS["purple"][1]) == 2
    payload["display_name"] = " "
    assert other.post("/account/settings", data=payload).status_code == 302
    assert "alice!" in other.get("/profile-preview").text


@pytest.mark.parametrize(
    "field,value",
    [
        ("display_name", "a" * 41),
        ("display_name", "a\nb"),
        ("profile_icon", "unknown"),
        ("profile_color", "url(example)"),
    ],
)
def test_invalid_profile_is_not_saved(account, field, value):
    data = {
        "settings_section": "profile",
        "display_name": "Ana",
        "profile_icon": "car",
        "profile_color": "red",
    }
    data[field] = value
    assert (
        account.client.post("/account/settings", data=data).status_code == 400
    )
    assert "display_name" not in account.users["alice"]


def test_random_profile_choices_preserve_existing_preferences(monkeypatch):
    from profile_icons import assign_missing_profile_choices

    choices = iter(["owl", "mint", "bike", "navy"])
    monkeypatch.setattr("profile_icons.secrets.choice", lambda _: next(choices))
    user = {}
    assert assign_missing_profile_choices(user)
    assert user == {"profile_icon": "owl", "profile_color": "mint"}
    assert not assign_missing_profile_choices(user)
    user.pop("profile_icon")
    assert assign_missing_profile_choices(user)
    assert user == {"profile_icon": "bike", "profile_color": "mint"}
    user.pop("profile_color")
    assert assign_missing_profile_choices(user)
    assert user == {"profile_icon": "bike", "profile_color": "navy"}


def test_index_tree_card_follows_navigation_access(account):
    account.app.jinja_env.globals["show_trees"] = True
    page = account.client.get("/profile-preview").text
    assert 'class="home-card home-card-tree" href="/rodovnik/"' in page
    assert 'src="/static/rodovnik-family.png"' in page
    account.app.jinja_env.globals["show_trees"] = False
    assert "home-card-tree" not in account.client.get("/profile-preview").text
