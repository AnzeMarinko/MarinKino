"""Optional usage locks apply to regular accounts without fitness gating."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_fitness import browser as browser_fixture
from test_fitness import gated as gated_fixture
from test_fitness import ui as ui_fixture

import fitness
import usage_lock
from usage_lock import (
    admin_schedule_for_storage,
    default_usage_lock,
    is_locked,
    usage_preferences,
)

ui = ui_fixture
gated = gated_fixture
browser = browser_fixture


@pytest.fixture
def locked(gated):
    gated.app.config.update(
        ADMIN=False,
        USAGE_LOCK={
            "enabled": True,
            "start": "00:00",
            "end": "05:00",
        },
    )
    gated.app.add_url_rule(
        "/account/settings",
        "auth.account_settings",
        lambda: "settings",
    )
    return gated


@pytest.mark.parametrize(
    "start,end,hour,minute,expected",
    [
        ("00:00", "05:00", 0, 0, True),
        ("00:00", "05:00", 4, 59, True),
        ("00:00", "05:00", 5, 0, False),
        ("22:30", "07:15", 22, 29, False),
        ("22:30", "07:15", 22, 30, True),
        ("22:30", "07:15", 7, 14, True),
        ("22:30", "07:15", 7, 15, False),
        ("10:00", "15:00", 12, 0, True),
        ("10:00", "15:00", 15, 0, False),
    ],
)
def test_server_lock_windows(
    locked, monkeypatch, start, end, hour, minute, expected
):
    locked.app.config["USAGE_LOCK"].update(start=start, end=end)
    locked.client.set_cookie("marinkino_device_timezone", "Europe%2FLjubljana")
    monkeypatch.setattr(
        fitness,
        "now_local",
        lambda: datetime(
            2026,
            10,
            15,
            hour,
            minute,
            tzinfo=fitness.LOCAL_ZONE,
        ),
    )
    with patch("fitness_access.read_state", wraps=fitness.read_state) as reads:
        response = locked.client.get("/movies")
        assert response.status_code == (302 if expected else 200)
        if expected:
            assert reads.call_count == 0
            assert response.location == "/account/usage-lock"
            assert (
                locked.client.get("/movies/file/movie.mp4").status_code == 302
            )
            assert (
                locked.client.post("/music/rate", json={}).status_code == 423
            )
        for path in ("/blog", "/account/settings", "/account/usage-lock"):
            assert locked.client.get(path).status_code == 200


def test_disabled_defaults_leave_regular_accounts_unrestricted(
    locked, monkeypatch
):
    assert not default_usage_lock()["enabled"]
    assert default_usage_lock(True)["enabled"]
    locked.app.config["USAGE_LOCK"] = default_usage_lock()
    locked.client.set_cookie("marinkino_device_timezone", "Europe%2FLjubljana")
    monkeypatch.setattr(
        fitness,
        "now_local",
        lambda: datetime(
            2026,
            10,
            15,
            2,
            0,
            tzinfo=fitness.LOCAL_ZONE,
        ),
    )
    assert locked.client.get("/movies").status_code == 200
    assert not is_locked(default_usage_lock(), fitness.now_local())


def test_browser_regular_account_locks_without_reload_and_unlocks(
    locked, browser
):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.install(
        time=datetime(
            2026,
            10,
            14,
            23,
            49,
            50,
            tzinfo=fitness.LOCAL_ZONE,
        )
    )
    page.goto(browser.base + "/page")
    expect(page.locator("#admin-night-warning")).to_have_count(0)
    page.clock.run_for(10000)
    expect(page.locator("#admin-night-warning")).to_contain_text("čez 10 min")
    page.clock.set_system_time(
        datetime(
            2026,
            10,
            15,
            0,
            0,
            tzinfo=fitness.LOCAL_ZONE,
        )
    )
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page).to_have_url(browser.base + "/account/usage-lock")
    page.clock.set_system_time(
        datetime(
            2026,
            10,
            15,
            5,
            0,
            tzinfo=fitness.LOCAL_ZONE,
        )
    )
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page).to_have_url(browser.base + "/")


@pytest.mark.parametrize(
    "start,end,fallback_start,fallback_end",
    [
        ("01:00", "04:00", "00:00", "05:00"),
        ("21:00", "04:00", "21:00", "05:00"),
        ("01:00", "08:00", "00:00", "08:00"),
        ("05:00", "04:00", "05:00", "05:00"),
    ],
)
def test_admin_relaxations_expire_at_midnight_preserving_stricter_limits(
    start, end, fallback_start, fallback_end
):
    today = datetime(2026, 10, 14, 23, 59, tzinfo=fitness.LOCAL_ZONE)
    requested = {"enabled": True, "start": start, "end": end}
    stored = admin_schedule_for_storage(requested, local=today)
    user = SimpleNamespace(is_admin=True, usage_lock=stored)
    active = usage_preferences(user, local=today)
    assert active["start"] == start
    assert active["end"] == end
    assert active["temporary_date"] == "2026-10-14"
    fallback = {
        "enabled": True, "start": fallback_start, "end": fallback_end
    }
    assert active["fallback"] == fallback
    assert usage_preferences(user, local=today + timedelta(minutes=1)) == (
        fallback
    )
    assert usage_preferences(user, local=today - timedelta(days=1)) == fallback
    assert user.usage_lock == stored


def test_admin_expiry_is_enforced_by_server_on_next_day(locked, monkeypatch):
    clock = [datetime(2026, 10, 14, 4, 30, tzinfo=fitness.LOCAL_ZONE)]
    monkeypatch.setattr(fitness, "now_local", lambda: clock[0])
    locked.app.config.update(
        ADMIN=True,
        USAGE_LOCK=admin_schedule_for_storage(
            {"enabled": True, "start": "00:00", "end": "04:00"},
            local=clock[0],
        ),
    )
    locked.client.set_cookie("marinkino_device_timezone", "Europe%2FLjubljana")
    # Health still gates this admin; today's temporary night lock has ended.
    assert locked.client.get("/movies").location == "/health"
    clock[0] += timedelta(days=1)
    assert locked.client.get("/movies").location == "/account/usage-lock"


def test_temporary_date_uses_device_zone_and_invalid_zone_falls_back(
    locked, monkeypatch
):
    moment = datetime(2026, 10, 14, 23, 30, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    monkeypatch.setattr(usage_lock, "datetime", Clock)
    preferences = {"enabled": True, "start": "01:00", "end": "04:00"}
    for zone, expected_date in [
        ("America%2FNew_York", "2026-10-14"),
        ("Europe%2FLjubljana", "2026-10-15"),
        ("invalid-zone", "2026-10-15"),
    ]:
        with locked.app.test_request_context(
            headers={"Cookie": f"marinkino_device_timezone={zone}"}
        ):
            stored = admin_schedule_for_storage(preferences)
            assert stored["temporary"]["date"] == expected_date


def test_browser_admin_relaxation_expires_without_reload(
    gated, browser, monkeypatch
):
    from playwright.sync_api import expect
    from test_fitness import complete_plan, create

    clock = [datetime(2026, 10, 14, 23, 49, 50, tzinfo=fitness.LOCAL_ZONE)]
    monkeypatch.setattr(fitness, "now_local", lambda: clock[0])
    monkeypatch.setattr(usage_lock, "device_local_now", lambda: clock[0])
    gated.app.config["USAGE_LOCK"] = admin_schedule_for_storage(
        {"enabled": True, "start": "01:00", "end": "08:00"},
        local=clock[0],
    )
    create(gated, "activities", kind="strength")
    plan = create(gated, "plan", kind="running", date="2026-10-14")
    complete_plan(gated, plan)
    page = browser.page
    page.clock.install(time=clock[0])
    page.goto(browser.base + "/page")
    expect(page).to_have_url(browser.base + "/page")
    page.clock.run_for(10000)
    expect(page.locator("#admin-night-warning")).to_contain_text(
        "zaklep ob 00:00 čez 10 min, do 08:00"
    )
    clock[0] = datetime(2026, 10, 15, 0, 0, tzinfo=fitness.LOCAL_ZONE)
    page.clock.set_system_time(clock[0])
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page).to_have_url(browser.base + "/account/usage-lock")
    assert page.evaluate("window.MarinkinoUsageLock.config.start") == "00:00"
    assert page.evaluate("window.MarinkinoUsageLock.config.end") == "08:00"
