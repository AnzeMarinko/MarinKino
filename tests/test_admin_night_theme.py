"""Account night palettes follow device clocks and preserve readable charts."""

from datetime import datetime

import pytest
from flask import render_template
from test_fitness import browser as browser_fixture
from test_fitness import ui as ui_fixture

import fitness

ui = ui_fixture
browser = browser_fixture


@pytest.fixture
def themed(ui):
    ui.app.add_url_rule(
        "/admin/blog/new",
        "admin.blog_new",
        lambda: render_template("admin_blog_edit.html", post=None),
    )
    ui.app.add_url_rule(
        "/admin/logs",
        "admin.logs",
        lambda: render_template("admin_logs.html", system_log="Log"),
    )

    @ui.app.get("/blog/<post_id>", endpoint="blog.blog_post")
    def blog(post_id):
        return render_template(
            "blog_post.html",
            post={
                "id": post_id,
                "title": "Večerni zapis",
                "published": True,
                "created_at": "2026-10-14",
                "content_html": "<p>Zapis</p><blockquote>Misli</blockquote>",
            },
            blog_copy={"subscribe": "Naroči se"},
        )

    @ui.app.context_processor
    def preferences():
        return {
            "night_theme": ui.app.config.get(
                "NIGHT_THEME",
                {
                    "enabled": True,
                    "start": "23:00",
                    "end": "05:00",
                },
            )
        }

    ui.app.add_url_rule(
        "/account/settings",
        "auth.account_settings",
        lambda: render_template("account_settings.html"),
    )
    ui.app.add_url_rule(
        "/account/history",
        "movies.watch_history",
        lambda: render_template(
            "watch_history.html",
            movies=[
                {
                    "title": "Večerni film",
                    "folder": "/01-animirani-filmi/Film",
                    "category": "animirani-filmi",
                    "watch_ratio": 45,
                }
            ],
        ),
    )
    return ui


def test_theme_assets_are_for_all_signed_in_users(themed):
    for path in ("/health", "/admin/blog/new", "/blog/one"):
        response = themed.client.get(path)
        assert response.status_code == 200
        assert "admin_night_theme.js" in response.text
        assert "admin_night_theme.css" in response.text
    themed.app.config["ADMIN"] = False
    response = themed.client.get("/blog/one")
    assert "admin_night_theme.js" in response.text
    assert "admin_night_theme.css" in response.text
    themed.app.config["AUTHENTICATED"] = False
    response = themed.client.get("/blog/one")
    assert "admin_night_theme.js" not in response.text
    assert "admin_night_theme.css" not in response.text


@pytest.mark.parametrize(
    "hour,minute,dark",
    [
        (21, 59, False),
        (22, 0, False),
        (22, 59, False),
        (23, 0, True),
        (23, 59, True),
        (0, 0, True),
        (4, 59, True),
        (5, 0, False),
    ],
)
def test_browser_device_theme_boundaries(themed, browser, hour, minute, dark):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.set_fixed_time(
        datetime(2026, 10, 14, hour, minute, tzinfo=fitness.LOCAL_ZONE)
    )
    page.goto(browser.base + "/health")
    expect(page.locator("html[data-admin-night-theme]")).to_have_count(
        1 if dark else 0
    )
    if dark:
        expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")
        expect(page.locator("body")).to_have_css(
            "background-color", "rgb(20, 19, 17)"
        )
        expect(page.locator("#fitness-access-panel")).to_have_css(
            "background-color", "rgb(33, 30, 26)"
        )
        expect(page.locator("body")).to_have_css("color", "rgb(228, 216, 197)")
    else:
        expect(page.locator("body")).not_to_have_css(
            "background-color", "rgb(20, 19, 17)"
        )


@pytest.mark.parametrize(
    "path,surface",
    [
        ("/admin/blog/new", ".card"),
        ("/blog/one", ".blog-article"),
        ("/admin/logs", ".admin-panel"),
    ],
)
def test_browser_blog_editor_and_admin_surfaces(
    themed, browser, path, surface
):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.set_fixed_time(
        datetime(2026, 10, 14, 23, 0, tzinfo=fitness.LOCAL_ZONE)
    )
    page.goto(browser.base + path)
    expect(page).to_have_url(browser.base + path)
    expect(page.locator(surface).first).to_have_css(
        "background-color", "rgb(33, 30, 26)"
    )
    expect(page.locator(".site-navbar")).to_have_css(
        "background-color", "rgb(33, 30, 26)"
    )
    if path == "/admin/blog/new":
        expect(page.locator("#title")).to_have_css(
            "background-color", "rgb(20, 19, 17)"
        )
        page.locator("#title").fill("Večerni osnutek")
        expect(page.locator("#title")).to_have_value("Večerni osnutek")
    if path == "/blog/one":
        expect(page.locator("blockquote")).to_have_css(
            "background-color", "rgb(33, 30, 26)"
        )


def test_browser_theme_switches_without_requests_and_recovers_after_sleep(
    themed, browser
):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.install(
        time=datetime(2026, 10, 14, 22, 59, 50, tzinfo=fitness.LOCAL_ZONE)
    )
    page.goto(browser.base + "/health")
    expect(page.locator("html[data-admin-night-theme]")).to_have_count(0)
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.clock.run_for(10000)
    expect(page.locator("html")).to_have_attribute(
        "data-admin-night-theme", ""
    )
    page.clock.set_system_time(
        datetime(2026, 10, 15, 4, 59, 50, tzinfo=fitness.LOCAL_ZONE)
    )
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.clock.run_for(10000)
    expect(page.locator("html[data-admin-night-theme]")).to_have_count(0)
    assert requests == []
    page.clock.set_system_time(
        datetime(2026, 10, 15, 23, 0, tzinfo=fitness.LOCAL_ZONE)
    )
    page.evaluate("window.dispatchEvent(new Event('pageshow'))")
    expect(page.locator("html")).to_have_attribute(
        "data-admin-night-theme", ""
    )


@pytest.mark.parametrize(
    "enabled,start,end,hour,minute,dark",
    [
        (False, "23:00", "05:00", 23, 0, False),
        (True, "21:30", "07:15", 21, 29, False),
        (True, "21:30", "07:15", 21, 30, True),
        (True, "21:30", "07:15", 7, 14, True),
        (True, "21:30", "07:15", 7, 15, False),
        (True, "10:00", "15:00", 12, 0, True),
        (True, "10:00", "15:00", 15, 0, False),
    ],
)
def test_browser_regular_user_preferences(
    themed, browser, enabled, start, end, hour, minute, dark
):
    from playwright.sync_api import expect

    themed.app.config.update(
        ADMIN=False,
        NIGHT_THEME={
            "enabled": enabled,
            "start": start,
            "end": end,
        },
    )
    page = browser.page
    page.clock.set_fixed_time(
        datetime(2026, 10, 14, hour, minute, tzinfo=fitness.LOCAL_ZONE)
    )
    page.goto(browser.base + "/account/settings")
    expect(page.locator("html[data-admin-night-theme]")).to_have_count(
        1 if dark else 0
    )
    expect(page.locator("#night-start")).to_have_value(start)
    expect(page.locator("#night-end")).to_have_value(end)


def test_browser_account_pages_contrast_forms_and_mobile_layout(
    themed, browser
):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.set_fixed_time(
        datetime(2026, 10, 14, 23, 0, tzinfo=fitness.LOCAL_ZONE)
    )
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 844})
        page.goto(browser.base + "/account/settings")
        expect(page.locator(".auth-description").first).to_have_css(
            "color", "rgb(187, 173, 152)"
        )
        expect(page.locator("#night-mode")).to_have_css(
            "color", "rgb(228, 216, 197)"
        )
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )
        page.locator("#generate-password").click()
        assert len(page.locator("#password").input_value()) == 20
        assert page.locator("#password_confirm").input_value() == (
            page.locator("#password").input_value()
        )
    page.screenshot(
        path="/private/tmp/marinkino-account-night.png", full_page=True
    )
    page.goto(browser.base + "/account/history")
    expect(page.locator(".watch-history a")).to_have_attribute(
        "href", "/movies/play/01-animirani-filmi/Film"
    )
    expect(page.locator(".watch-history .badge")).to_have_text(
        "animirani-filmi"
    )
    expect(page.locator(".watch-history progress")).to_have_attribute(
        "value", "45"
    )


def test_browser_plotly_layers_and_fitness_chart_contrast(themed, browser):
    from playwright.sync_api import expect

    page = browser.page
    page.clock.set_fixed_time(
        datetime(2026, 10, 14, 23, 0, tzinfo=fitness.LOCAL_ZONE)
    )
    page.goto(browser.base + "/account/settings")
    page.add_script_tag(url=browser.base + "/static/vendor/plotly.min.js")
    page.evaluate("""async () => {
        const plot = document.createElement('div');
        plot.id = 'contrast-plot';
        document.querySelector('main').appendChild(plot);
        await Plotly.newPlot(plot, [{
            x: [1, 2, 3], y: [1, 3, 2], type: 'scatter',
            mode: 'lines+markers', name: 'Meritve',
            line: {color: '#256b73'}
        }], {height: 300, showlegend: true, font: {color: '#536779'}});
        const chart = document.createElement('div');
        chart.className = 'fitness-chart';
        chart.innerHTML = '<svg><polyline stroke="#256b73" ' +
            'points="0,10 50,5"/>' +
            '<g class="fitness-chart-tooltip"><rect fill="#fff"/>' +
            '<text fill="#21364b">Meritev</text></g></svg>';
        document.querySelector('main').appendChild(chart);
    }""")
    expect(page.locator("#contrast-plot .main-svg").first).to_have_css(
        "background-color", "rgba(0, 0, 0, 0)"
    )
    expect(page.locator("#contrast-plot .legendtext")).to_have_css(
        "fill", "rgb(228, 216, 197)"
    )
    expect(page.locator(".fitness-chart-tooltip rect")).to_have_css(
        "fill", "rgb(45, 40, 34)"
    )
    expect(page.locator(".fitness-chart-tooltip text")).to_have_css(
        "fill", "rgb(187, 173, 152)"
    )
    expect(page.locator(".fitness-chart polyline")).to_have_css(
        "stroke", "rgb(142, 213, 217)"
    )
    page.locator("#contrast-plot").screenshot(
        path="/private/tmp/marinkino-chart-night.png"
    )
