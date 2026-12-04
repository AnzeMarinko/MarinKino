"""Optional usage locks apply to regular accounts without fitness gating."""

from datetime import datetime
from unittest.mock import patch

import pytest
from test_fitness import browser as browser_fixture
from test_fitness import gated as gated_fixture
from test_fitness import ui as ui_fixture

import fitness
from usage_lock import default_usage_lock, is_locked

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
