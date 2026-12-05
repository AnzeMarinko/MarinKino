"""Private journals, configurable activity gates and screening ranges."""

from datetime import date

import pytest
from test_fitness import browser as browser_fixture
from test_fitness import create, state
from test_fitness import gated as gated_fixture
from test_fitness import ui as ui_fixture

import fitness
from health_reference import reference_ranges
from usage_lock import usage_preferences

ui = ui_fixture
gated = gated_fixture
browser = browser_fixture


def test_regular_health_access_and_owner_isolation(ui):
    ui.app.config["ADMIN"] = False
    assert ui.client.get("/health").status_code == 200
    assert 'aria-label="Administracija"' not in ui.client.get("/health").text
    assert (
        ui.client.put(
            "/health/profile",
            json={
                "birth_month": "1990-04",
                "sex": "female",
                "height_cm": 170,
            },
        ).status_code
        == 200
    )
    assert state(ui)["profile"]["sex"] == "female"
    assert state(ui)["profile"]["birth_month"] == "1990-04"
    record = create(ui, "activities", kind="strength", load_kg=17.5)
    plan = create(ui, "plan", kind="strength", date="2026-10-14")
    first_id = ui.app.config["USER_ID"]
    ui.app.config["USER_ID"] = "other-member"
    journal = state(ui)
    assert journal["profile"]["birth_month"] is None
    assert journal["activities"] == []
    for method in (ui.client.put, ui.client.delete):
        result = method(
            f"/health/activities/{record['id']}", json={"kind": "strength"}
        )
        assert result.status_code == 404
    assert (
        ui.client.post(
            f"/health/plan/{plan['id']}/complete", json={}
        ).status_code
        == 404
    )
    ui.app.config["ADMIN"] = True
    assert state(ui)["activities"] == []
    ui.app.config["USER_ID"] = first_id
    assert state(ui)["activities"][0]["load_kg"] == 17.5
    response = ui.client.get("/health/data")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert ui.client.get("/health").text.count("fingerprint.js") == 0


@pytest.mark.parametrize("days", [4, 7, 14])
def test_regular_account_opt_in_and_count_period_gate(gated, days):
    gated.app.config["ADMIN"] = False
    assert gated.client.get("/movies").status_code == 200
    payload = {
        "enforce_activity": True,
        "endurance_count": 2,
        "endurance_days": days,
        "strength_count": 1,
        "strength_days": days,
    }
    assert gated.client.put("/health/profile", json=payload).status_code == 200
    assert gated.client.get("/movies").status_code == 302
    oldest = fitness.now_local().date() - fitness.timedelta(days=days - 1)
    old = create(
        gated, "activities", kind="running", timestamp=f"{oldest}T00:00"
    )
    create(gated, "activities", kind="cycling")
    create(gated, "activities", kind="strength", load_kg=10)
    assert gated.client.get("/movies").status_code == 200
    gated.client.delete(f"/health/activities/{old['id']}")
    assert gated.client.get("/movies").status_code == 302
    assert state(gated)["activity_recency"][0]["status"] == "red"
    payload["enforce_activity"] = False
    assert gated.client.put("/health/profile", json=payload).status_code == 200
    assert gated.client.get("/movies").status_code == 200


def test_admin_cannot_disable_activity_and_legacy_flag_cannot_bypass(gated):
    assert (
        gated.client.put(
            "/health/profile", json={"enforce_activity": False}
        ).status_code
        == 400
    )
    assert gated.client.get("/movies").status_code == 302
    assert (
        gated.client.put(
            "/health/profile", json={"endurance_count": 0}
        ).status_code
        == 400
    )
    assert state(gated)["profile"]["enforce_activity"] is True


@pytest.mark.parametrize(
    "start,end,expected_start,expected_end",
    [
        ("23:00", "04:00", "23:00", "05:00"),
        ("01:00", "06:00", "00:00", "06:00"),
        ("22:59", "05:00", "22:59", "05:00"),
        ("21:00", "08:00", "21:00", "08:00"),
        ("01:01", "05:00", "00:00", "05:00"),
        ("00:00", "06:01", "00:00", "06:01"),
        ("00:00", "03:59", "00:00", "05:00"),
    ],
)
def test_admin_schedule_read_policy(start, end, expected_start, expected_end):
    from types import SimpleNamespace

    user = SimpleNamespace(
        is_admin=True,
        usage_lock={
            "enabled": True,
            "start": start,
            "end": end,
        },
    )
    result = usage_preferences(user)
    assert result == {
        "enabled": True,
        "start": expected_start,
        "end": expected_end,
    }
    user.usage_lock["enabled"] = False
    assert usage_preferences(user)["enabled"]


def test_reference_ranges_age_month_boundaries_and_sex():
    profile = {"height_cm": 180, "birth_month": "2006-11", "sex": "female"}
    child = reference_ranges(profile, date(2026, 10, 14))
    assert child["age_years"] == 19
    assert child["bmi_bands"] == []
    adult = reference_ranges(profile, date(2026, 11, 1))
    assert adult["age_years"] == 20
    assert adult["bmi_bands"][1]["low_kg"] == 59.9
    assert adult["bmi_bands"][1]["high_kg"] == 81
    assert adult["waist_limit_cm"] == 90
    profile["sex"] = "male"
    assert reference_ranges(profile, date(2026, 11, 1)) == adult


@pytest.mark.parametrize(
    "payload",
    [
        {"birth_month": "2027-01"},
        {"birth_month": "2000-02-01"},
        {"birth_month": "2000-13"},
        {"sex": "invalid"},
        {"endurance_days": 0},
        {"strength_count": 1.5},
        {"min_weight_kg": 80, "target_weight_kg": 70},
        {"target_waist_cm": 90, "max_waist_cm": 85},
    ],
)
def test_profile_validation_preserves_existing_data(ui, payload):
    before = state(ui)["profile"]
    assert ui.client.put("/health/profile", json=payload).status_code == 400
    assert state(ui)["profile"] == before


def test_weight_colors_use_calendar_months(ui):
    for day, expected in (
        ("2026-10-01", "green"),
        ("2026-09-30", "yellow"),
        ("2026-09-14", "orange"),
        ("2026-08-14", "red"),
    ):
        value = fitness.weighing_status(
            [{"timestamp": f"{day}T12:00+02:00", "weight_kg": 70}],
            today=date(2026, 10, 14),
        )
        color = (
            "red"
            if value["red"]
            else "orange"
            if value["orange"]
            else "yellow"
            if value["days"] >= 14
            else "green"
        )
        assert color == expected


def test_browser_private_health_profile_and_weights(ui, browser):
    from playwright.sync_api import expect

    ui.app.config["ADMIN"] = False
    page = browser.page
    page.goto(browser.base + "/health")
    expect(page.locator(".admin-nav")).to_contain_text(
        "Uporabniške nastavitve"
    )
    page.get_by_role("tab", name="Nastavitve", exact=True).click()
    page.locator("#fitness-height").fill("180")
    page.locator("#fitness-sex").select_option("female")
    page.locator("#fitness-birth-month-select").select_option("04")
    page.locator("#fitness-birth-year").select_option("1990")
    expect(page.locator("#fitness-birth-month-select option")).to_have_count(
        13
    )
    years = page.locator("#fitness-birth-year option").evaluate_all(
        "options => options.map(option => option.value).filter(Boolean)"
    )
    assert years == [str(year) for year in range(2016, 1925, -1)]
    expect(page.locator("#fitness-reference")).to_contain_text("59,9–81 kg")
    assert state(ui)["profile"]["birth_month"] is None
    page.locator("#fitness-min_weight_kg").fill("65")
    page.locator("#fitness-max_weight_kg").fill("85")
    page.locator("#fitness-target-weight").fill("75")
    page.get_by_role(
        "button", name="Shrani nastavitve", exact=True
    ).first.click()
    expect(page.locator("#fitness-reference")).to_contain_text("59,9–81 kg")
    assert state(ui)["profile"]["birth_month"] == "1990-04"
    assert state(ui)["profile"]["sex"] == "female"
    page.reload()
    page.get_by_role("tab", name="Nastavitve", exact=True).click()
    expect(page.locator("#fitness-birth-year")).to_have_value("1990")
    expect(page.locator("#fitness-birth-month-select")).to_have_value("04")
    expect(page.locator("#fitness-sex")).to_have_value("female")
    for width in (320, 390, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )
    page.screenshot(
        path="/private/tmp/marinkino-private-health.png", full_page=True
    )
    page.get_by_role("tab", name="Dnevnik aktivnosti", exact=True).click()
    page.get_by_role("button", name="Dodaj aktivnost", exact=True).click()
    page.locator("#session-kind").select_option("strength")
    expect(page.locator("#session-kind-description")).to_contain_text(
        "Vadba z lastno težo in utežmi"
    )
    page.locator("#session-load").fill("12.5")
    page.get_by_role("button", name="Shrani aktivnost", exact=True).click()
    expect(page.locator("#fitness-session-dialog")).not_to_be_visible()
    expect(page.locator("#fitness-activities")).to_contain_text("12,5 kg")
    assert state(ui)["activities"][0]["load_kg"] == 12.5


def test_health_requests_are_excluded_from_statistics_and_referrers(ui):
    from unittest.mock import Mock

    from security_http import record_response

    redis = Mock()

    @ui.app.after_request
    def analytics(response):
        return record_response(response, redis)

    assert ui.client.get("/health").status_code == 200
    response = ui.client.get("/health/data")
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert not redis.mock_calls
    from bs4 import BeautifulSoup

    page = BeautifulSoup(ui.client.get("/health").text, "html.parser")
    assert all(
        form.get("method") == "post"
        for form in page.select(".health-page form")
    )


def test_https_health_profile_requires_same_origin_referrer(ui, caplog):
    from bs4 import BeautifulSoup

    ui.app.config["WTF_CSRF_ENABLED"] = True
    origin = "https://example.test"
    page = ui.client.get("/health", base_url=origin)
    assert page.headers["Referrer-Policy"] == "same-origin"
    token = BeautifulSoup(page.text, "html.parser").select_one(
        'meta[name="csrf-token"]'
    )["content"]
    payload = {"sex": "female", "birth_month": "1996-07"}
    headers = {"X-CSRFToken": token}

    missing = ui.client.put(
        "/health/profile", base_url=origin, json=payload, headers=headers
    )
    assert missing.status_code == 400
    assert "manjka podatek o izvoru" in missing.json["error"]
    assert "reason=missing_referrer" in caplog.text
    assert "1996-07" not in caplog.text and "female" not in caplog.text

    headers["Referer"] = "https://attacker.invalid/health"
    rejected = ui.client.put(
        "/health/profile", base_url=origin, json=payload, headers=headers
    )
    assert rejected.status_code == 400
    assert "izvor zahteve se ne ujema" in rejected.json["error"]

    headers["Referer"] = origin + "/health"
    invalid = ui.client.put(
        "/health/profile",
        base_url=origin,
        json=payload,
        headers={**headers, "X-CSRFToken": "invalid"},
    )
    assert invalid.status_code == 400
    assert "Varnostni žeton" in invalid.json["error"]
    assert "reason=invalid_token" in caplog.text

    saved = ui.client.put(
        "/health/profile", base_url=origin, json=payload, headers=headers
    )
    assert saved.status_code == 200
    assert saved.json["profile"]["sex"] == "female"
    assert saved.json["profile"]["birth_month"] == "1996-07"


def test_health_validation_error_logged_without_private_values(ui, caplog):
    response = ui.client.put(
        "/health/profile", json={"sex": "private-invalid-value"}
    )
    assert response.status_code == 400
    assert "Izberi veljaven spol" in response.json["error"]
    assert "Health validation failed: endpoint=fitness.profile" in caplog.text
    assert "private-invalid-value" not in caplog.text


def test_legacy_health_routes_preserve_account_ownership(ui):
    ui.app.register_blueprint(
        ui.module.fitness_bp,
        name="legacy_fitness",
        url_prefix="/admin/fitness",
    )
    ui.app.config["ADMIN"] = False
    entry = create(ui, "measurements", weight_kg=72)
    assert (
        ui.client.get("/admin/fitness/data").json["measurements"][0]["id"]
        == entry["id"]
    )
    ui.app.config["USER_ID"] = "different-member"
    response = ui.client.get("/admin/fitness/data?user_id=admin-one")
    assert response.json["measurements"] == []
    assert (
        ui.client.delete(
            f"/admin/fitness/measurements/{entry['id']}"
        ).status_code
        == 404
    )


def test_browser_private_reference_dark_contrast(ui, browser):
    from datetime import datetime

    from playwright.sync_api import expect

    ui.app.config["ADMIN"] = False
    ui.client.put(
        "/health/profile",
        json={
            "height_cm": 180,
            "birth_month": "1990-04",
            "sex": "male",
        },
    )
    page = browser.page
    page.clock.set_fixed_time(
        datetime(
            2026,
            10,
            14,
            23,
            0,
            tzinfo=fitness.LOCAL_ZONE,
        )
    )
    page.goto(browser.base + "/health")
    page.get_by_role("tab", name="Nastavitve", exact=True).click()
    page.locator("#fitness-reference-details > summary").click()
    band = page.locator(".fitness-reference-bands [data-band='1']").first
    expect(band).to_have_css("background-color", "rgb(45, 40, 34)")
    expect(band).to_have_css("color", "rgb(182, 228, 188)")
    reference = page.locator("#fitness-reference")
    for value in (
        "Pas/višina 0,4–0,5",
        "Pas/višina 0,5–0,6",
        "Pas/višina 0,6–0,7",
    ):
        expect(reference).to_contain_text(value)
    bmi_help = reference.locator(".fitness-bmi-help p")
    expect(bmi_help).not_to_be_visible()
    reference.get_by_label("Kako izračunamo ITM?").click()
    expect(bmi_help).to_be_visible()
    expect(bmi_help).to_contain_text("75 kg ÷ (1,80 m × 1,80 m) ≈ 23,1")
    reference.get_by_label("Kako izračunamo ITM?").click()
    expect(bmi_help).not_to_be_visible()
    help_text = reference.locator(".fitness-ratio-help p")
    expect(help_text).not_to_be_visible()
    reference.get_by_label("Kako izračunamo razmerje pas/višina?").click()
    expect(help_text).to_be_visible()
    expect(help_text).to_contain_text("90 cm ÷ 180 cm = 0,5")

    page.locator("#fitness-reference").screenshot(
        path="/private/tmp/marinkino-health-reference-dark.png"
    )
    page.locator("#fitness-birth-year").select_option("2012")
    expect(page.locator("#fitness-reference")).to_contain_text("krivuljami")
    expect(page.locator(".fitness-reference-bands")).to_have_count(0)
    assert state(ui)["profile"]["birth_month"] == "1990-04"


def test_video_csp_is_limited_to_private_health_panels(ui):
    from security_http import add_headers

    @ui.app.after_request
    def headers(response):
        return add_headers(response)

    page = ui.client.get("/health")
    assert (
        "https://www.youtube-nocookie.com"
        in page.headers["Content-Security-Policy"]
    )
    for path in ("/", "/health/data"):
        response = ui.client.get(path)
        assert (
            "youtube-nocookie"
            not in response.headers["Content-Security-Policy"]
        )
    ui.app.config["AUTHENTICATED"] = False
    assert (
        "youtube-nocookie"
        not in ui.client.get("/health").headers["Content-Security-Policy"]
    )


def test_browser_updated_advice_videos_and_private_loading(ui, browser):
    from playwright.sync_api import expect

    ui.app.config["ADMIN"] = False
    page = browser.page
    calls = []

    def player(route):
        calls.append(route.request)
        route.fulfill(
            content_type="text/html", body="<body>Embedded player</body>"
        )

    page.route("https://www.youtube-nocookie.com/**", player)
    page.goto(browser.base + "/health")
    expect(
        page.locator("#fitness-suggestions .fitness-video-load")
    ).to_have_count(3)
    expect(page.locator("#fitness-suggestions iframe")).to_have_count(0)
    assert calls == []
    expect(page.locator(".fitness-kind-guide").first).not_to_contain_text(
        "undefined"
    )
    for video_id in ("_lDQBN32ZD4", "-hSma-BRzoo", "FeR-4_Opt-g"):
        page.locator(
            f'#fitness-suggestions [data-health-video="{video_id}"]'
        ).click()
        frame = page.locator(
            f'iframe[src="https://www.youtube-nocookie.com/embed/{video_id}?rel=0"]'
        )
        expect(frame).to_have_attribute("referrerpolicy", "origin")
        expect(
            page.frame_locator(f'iframe[src*="{video_id}"]').locator("body")
        ).to_contain_text("Embedded player")
    assert len(calls) == 3
    assert all(
        call.headers.get("referer") == browser.base + "/" for call in calls
    )
    for width in (320, 390, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )
    page.get_by_role("tab", name="Dnevnik aktivnosti", exact=True).click()
    page.get_by_role("button", name="Dodaj aktivnost", exact=True).click()
    page.locator("#session-kind").select_option("cardio")
    expect(
        page.locator("#session-kind-description .fitness-video-load")
    ).to_have_count(2)
    page.locator(
        '#session-kind-description [data-health-video="-hSma-BRzoo"]'
    ).click()
    expect(page.locator("#session-kind-description iframe")).to_have_count(1)
    page.locator("#fitness-session-dialog [data-close]").first.click()
    expect(page.locator("#session-kind-description iframe")).to_have_count(0)
