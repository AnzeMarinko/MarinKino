"""Public blog layout, search, reading navigation and localized forms."""

import pytest
from flask import g
from playwright.sync_api import expect
from test_admin_memes_ui import browser as browser_fixture
from test_blog_translation import blog as blog_fixture

ui = blog_fixture
browser = browser_fixture


@pytest.mark.parametrize("path", ["/blog", "/blog/javno"])
def test_browser_signup_docks_peeks_and_returns_inline(
    public_blog, browser, path
):
    public_blog.posts["javno"]["content"] += (
        "<p>Daljši zapis za mirno branje in razmislek.</p>" * 40
    )
    page = browser.page
    for width in (390, 1440):
        page.set_viewport_size({"width": width, "height": 844})
        page.goto(browser.base + path)
        banner = page.locator("#blog-subscribe-banner")
        expect(banner).to_have_class("blog-subscribe-banner is-floating")
        rect = banner.bounding_box()
        assert 0 < rect["y"] < 844
        assert rect["y"] + rect["height"] == pytest.approx(844, abs=1)
        page.evaluate("window.scrollTo(0, 150)")
        expect(banner).to_have_class(
            "blog-subscribe-banner is-floating is-peeking"
        )
        page.wait_for_function("""() => {
            const rect = document.querySelector('#blog-subscribe-banner')
                .getBoundingClientRect();
            const visible = innerHeight - rect.top;
            return visible >= 43 && visible <= 45;
        }""")
        assert banner.locator("a").evaluate("element => element.inert")
        expect(banner.locator(".blog-kicker")).to_be_hidden()
        handle = page.get_by_role("button", name="Naroči se.", exact=True)
        expect(handle.locator(".bi-envelope-paper-heart")).to_be_visible()
        expect(handle.locator("span span")).to_have_text("Naroči se.")
        if width == 1440:
            handle.focus()
            page.keyboard.press("Enter")
        else:
            handle.click()
        expect(banner).to_have_class("blog-subscribe-banner is-floating")
        assert not banner.locator("a").evaluate("element => element.inert")
        page.evaluate("""async () => {
            for (let step = 0; step < 3; step++) {
                window.scrollBy({top: 4, behavior: 'instant'});
                await new Promise(requestAnimationFrame);
            }
        }""")
        expect(banner).to_have_class(
            "blog-subscribe-banner is-floating is-peeking"
        )
        page.locator("[data-subscribe-slot]").evaluate(
            "element => element.scrollIntoView({block: 'center'})"
        )
        expect(banner).to_have_class("blog-subscribe-banner")
        expect(banner.locator("a")).to_be_in_viewport()
        assert not banner.locator("a").evaluate("element => element.inert")
        page.evaluate("window.scrollTo(0, 0)")
        expect(banner).to_have_class("blog-subscribe-banner")
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )


def test_browser_blog_stays_light_at_night_and_respects_reduced_motion(
    public_blog, browser
):
    page = browser.page
    serializer = public_blog.app.session_interface.get_signing_serializer(
        public_blog.app
    )
    page.context.add_cookies([{
        "name": "session",
        "value": serializer.dumps({"_user_id": "member", "_fresh": True}),
        "url": browser.base,
    }])
    page.clock.set_fixed_time("2026-10-14T23:30:00")
    page.emulate_media(reduced_motion="reduce")
    page.goto(browser.base + "/movies")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")
    page.goto(browser.base + "/blog")
    assert page.locator("script[src*='admin_night_theme']").count() == 0
    assert page.locator("link[href*='admin_night_theme']").count() == 0
    expect(page.locator("html[data-admin-night-theme]")).to_have_count(0)
    banner = page.locator("#blog-subscribe-banner")
    assert banner.evaluate(
        "element => getComputedStyle(element).backgroundColor"
    ) == "rgb(237, 243, 232)"
    assert banner.evaluate(
        "element => getComputedStyle(element).transitionDuration"
    ) == "0s"
    page.evaluate("window.scrollTo({top: 150, behavior: 'instant'})")
    expect(banner).to_have_class(
        "blog-subscribe-banner is-floating is-peeking"
    )
    page.screenshot(path="/private/tmp/blog-signup-compact-mobile.png")
    page.goto(browser.base + "/movies")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")


@pytest.fixture
def public_blog(ui):
    ui.posts["javno"]["content"] = (
        "<h2>Prvi korak</h2><p>Besedilo za mirno branje.</p>"
        "<h3>Majhna misel</h3><p>Veselje v preprostih stvareh.</p>"
        "<h2>Drugi korak</h2><blockquote>Vsak dan nekaj dobrega.</blockquote>"
        "<pre>" + "long_code_" * 100 + "</pre>"
        "<table><tr><th>Naslov</th><th>Vrednost</th></tr>"
        "<tr><td>"
        + "daljsebesedilo" * 100
        + "</td><td>Podatek</td></tr></table>"
    )
    for slug, title in [("o-meni", "O avtorju"), ("o-blogu", "O blogu")]:
        ui.posts[slug] = dict(ui.posts["javno"], id=slug, title=title)
    return ui


def test_browser_blog_layout_and_localized_subscription(public_blog, browser):
    page = browser.page
    paths = [
        "/blog",
        "/blog/javno",
        "/blog/o-meni",
        "/blog/o-blogu",
        "/blog/pogoji-uporabe",
        "/blog/politika-zasebnosti",
        "/blog/subscribe?lang=sl",
        "/blog/subscribe?lang=ar",
    ]
    for width in [320, 390, 820, 1440]:
        page.set_viewport_size({"width": width, "height": 844})
        for path in paths:
            page.goto(browser.base + path)
            assert page.locator("h1").is_visible()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth + 1"
            )
            if width in [390, 1440]:
                name = (
                    path.replace("/", "-").replace("?", "-").replace("=", "-")
                )
                page.screenshot(
                    path=f"/private/tmp/blog-ui{name}-{width}.png",
                    full_page=True,
                )
    assert page.locator("html").get_attribute("dir") == "rtl"
    assert page.locator("#subscribe-email").get_attribute("dir") == "ltr"


def test_browser_blog_search_and_reading_navigation(public_blog, browser):
    page = browser.page
    page.goto(browser.base + "/blog")
    expect(page.locator("#blogSearchFeedback")).to_have_attribute(
        "aria-live", "polite"
    )
    assert page.locator(".blog-post-card h3").first.evaluate(
        "element => element.getBoundingClientRect().bottom < innerHeight"
    )
    page.get_by_role("searchbox", name="Poišči objavo").fill("cebelice")
    expect(page.locator("[data-blog-post]:visible")).to_have_count(1)
    assert "Čebelice" in page.locator("[data-blog-post]:visible").inner_text()
    page.locator("#blogSearch").fill("zzzzzzzzzz")
    expect(page.locator("#blogNoResults")).to_be_visible()
    page.get_by_role("button", name="Počisti iskanje").click()
    expect(page.locator("[data-blog-post]:visible")).to_have_count(4)
    assert page.locator("#blogSearch").evaluate(
        "(el) => el === document.activeElement"
    )
    page.goto(browser.base + "/blog/javno")
    page.locator("#blogToc summary").click()
    assert page.locator("#blogToc a").count() == 3
    page.get_by_role("link", name="Drugi korak", exact=True).click()
    assert page.url.endswith("#blog-section-3")
    assert page.locator("#blog-section-3").evaluate(
        "(el) => el.getBoundingClientRect().top >= 0"
    )
    expect(page.locator("#blog-section-3")).to_be_focused()
    page.locator(".blog-article-footer a").click()
    page.wait_for_url(browser.base + "/blog")


def test_browser_search_falls_back_to_get_navigation(public_blog, browser):
    page = browser.page
    page.goto(browser.base + "/blog")
    page.route(
        "**/blog?**",
        lambda route: route.fulfill(status=503, body="Unavailable")
        if "partial=1" in route.request.url
        else route.continue_(),
    )
    page.get_by_role("searchbox", name="Poišči objavo").fill("cebelice")
    page.wait_for_url("**/blog?q=cebelice")
    expect(page.locator("[data-blog-post]")).to_have_count(1)
    expect(page.locator("[data-blog-post]")).to_contain_text("Čebelice")


def test_browser_public_blog_works_with_enforced_csp(public_blog, browser):
    from security_http import add_headers

    @public_blog.app.before_request
    def nonce():
        g.csp_nonce = "test-page-nonce"

    public_blog.app.jinja_env.globals["csp_nonce"] = lambda: g.csp_nonce
    public_blog.app.after_request(add_headers)
    page = browser.page
    page.add_init_script("""
        window.policyViolations = [];
        document.addEventListener('securitypolicyviolation', event => {
            window.policyViolations.push(event.violatedDirective);
        });
    """)
    page.goto(browser.base + "/blog")
    page.get_by_role("searchbox", name="Poišči objavo").fill("cebelice")
    expect(page.locator("[data-blog-post]")).to_have_count(1)
    assert page.evaluate("window.policyViolations") == []
    page.get_by_role("link", name="Preberi: Čebelice", exact=True).click()
    expect(page.locator(".blog-related")).to_contain_text("Javna objava")
    expect(page.locator(".blog-related")).not_to_contain_text(
        "Zasebni osnutek"
    )
    assert page.evaluate("window.policyViolations") == []


def test_browser_subscription_keeps_same_origin_csrf_referrer(
    public_blog, browser
):
    page = browser.page
    captured = []

    def capture(route):
        if route.request.method == "POST":
            captured.append(route.request.headers)
            route.fulfill(status=200, body="Captured locally")
        else:
            route.continue_()

    page.route("**/blog/subscribe", capture)
    page.goto(browser.base + "/blog/subscribe?lang=sl")
    page.locator("#subscribe-email").fill("test@example.com")
    page.locator("#subscribe-terms").check()
    page.locator("button.submit").click()
    page.wait_for_load_state()
    assert captured[0]["referer"] == (
        browser.base + "/blog/subscribe?lang=sl"
    )


def test_browser_blog_without_javascript(public_blog, browser):
    context = browser.page.context.browser.new_context(
        java_script_enabled=False
    )
    page = context.new_page()
    try:
        page.goto(browser.base + "/blog")
        expect(page.locator("[data-blog-post]:visible")).to_have_count(4)
        assert page.locator(".blog-search").is_visible()
        expect(page.locator(".blog-subscribe-banner")).to_have_class(
            "blog-subscribe-banner"
        )
        expect(page.locator(".blog-subscribe-peek")).to_be_hidden()
        page.get_by_role(
            "link", name="Preberi: Javna objava", exact=True
        ).click()
        page.wait_for_url(browser.base + "/blog/javno")
        assert page.locator(".blog-content").is_visible()
    finally:
        context.close()


def test_browser_pagination_index_and_global_search(public_blog, browser):
    for number in range(1, 27):
        public_blog.posts[f"page-{number}"] = dict(
            public_blog.posts["javno"],
            id=f"page-{number}",
            title=f"Novejša objava {number}",
            created_at=f"2026-09-{number:02d}T12:00:00+00:00",
        )
    page = browser.page
    page.goto(browser.base + "/blog")
    expect(page.locator("[data-blog-post]")).to_have_count(12)
    page.get_by_role("link", name="Naslednja →", exact=True).click()
    expect(page.locator(".blog-page-current")).to_have_text("2")
    expect(page.locator("#blog-posts")).to_be_focused()
    assert "page=2" in page.url
    expect(page.locator("[data-blog-post]")).to_have_count(12)
    page.go_back()
    expect(page.locator(".blog-page-current")).to_have_text("1")
    page.locator("#blogIndex summary").click()
    expect(page.locator("#blogIndex a")).to_have_count(30)
    assert page.locator("#blogIndex time").count() == 30
    page.locator("#blogIndex summary").click()
    page.locator("#blogSearch").fill("cebelice")
    expect(page.locator("[data-blog-post]")).to_have_count(1)
    assert "Čebelice" in page.locator("[data-blog-post]").inner_text()
    assert "page=" not in page.url
    page.get_by_role("button", name="Počisti iskanje").click()
    expect(page.locator("[data-blog-post]")).to_have_count(12)
    assert page.locator("#blogSearch").evaluate(
        "el => el === document.activeElement"
    )
