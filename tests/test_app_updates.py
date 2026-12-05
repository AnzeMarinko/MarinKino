"""Installed-app resume checks. Run with MARINKINO_UI_BROWSER=1."""

import os
import threading
from pathlib import Path

import pytest
from flask import Flask, jsonify, render_template_string, request
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def installed_app():
    if os.environ.get("MARINKINO_UI_BROWSER") != "1":
        pytest.skip("Set MARINKINO_UI_BROWSER=1 to run browser checks")
    playwright = pytest.importorskip("playwright.sync_api")
    app = Flask(__name__, static_folder=str(ROOT / "src/static"))
    state = {
        "version": "first", "offline": False, "checks": 0, "editor": False,
        "music": False,
    }

    @app.get("/")
    def index():
        return render_template_string(
            """<!doctype html><html><head>
            <link rel="stylesheet" href="/theme.css?v={{ version }}">
            <script defer src="/static/js/app_updates.js"
              data-version="{{ version }}" data-version-url="/app-version">
            </script></head><body data-version="{{ version }}">
            <main id="main-content">
            <form {% if editor %}id="blogEditorForm"{% endif %}>
            <input name="setting"></form>
            {% if music %}<div class="music-app-container"><audio></audio></div>{% endif %}
            <video></video></main></body></html>""",
            version=state["version"],
            editor=state["editor"],
            music=state["music"],
        )

    @app.get("/theme.css")
    def theme():
        color = "red" if request.args["v"] == "first" else "green"
        return f"body {{color: {color};}}", {"Content-Type": "text/css"}

    @app.get("/app-version")
    def version():
        state["checks"] += 1
        if state["offline"]:
            return "Unavailable", 503
        return jsonify(version=state["version"]), {"Cache-Control": "no-store"}

    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            executable = os.environ.get("MARINKINO_BROWSER_EXECUTABLE")
            browser = runtime.chromium.launch(
                **({"executable_path": executable} if executable else {})
            )
            yield browser, f"http://127.0.0.1:{server.server_port}", state
            browser.close()
    finally:
        server.shutdown()
        thread.join()


def open_installed(browser, url, mode="standalone"):
    page = browser.new_page()
    if mode == "ios":
        page.add_init_script(
            "Object.defineProperty(navigator, 'standalone', {value: true})"
        )
    else:
        page.add_init_script("""const native = window.matchMedia;
            window.matchMedia = query => query === '(display-mode: standalone)'
                ? {matches: true} : native(query);""")
    page.goto(url + "/?keep=1")
    page.wait_for_timeout(500)
    return page


@pytest.mark.parametrize("mode", ["standalone", "ios"])
def test_resume_loads_new_css_preserving_url(installed_app, mode):
    browser, url, state = installed_app
    page = open_installed(browser, url, mode)
    assert state["checks"] >= 1
    assert page.locator("body").evaluate(
        "element => getComputedStyle(element).color"
    ) == "rgb(255, 0, 0)"
    state["version"] = "second"
    page.evaluate("window.dispatchEvent(new Event('pageshow'))")
    page.wait_for_function("document.body.dataset.version === 'second'")
    assert page.url == url + "/?keep=1"
    assert page.locator("body").evaluate(
        "element => getComputedStyle(element).color"
    ) == "rgb(0, 128, 0)"
    page.close()


def test_blog_edits_survive_resume_until_explicit_update(installed_app):
    browser, url, state = installed_app
    state["editor"] = True
    page = open_installed(browser, url)
    page.locator("input").fill("Unsaved setting")
    state["version"] = "second"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator("#app-update-notice").wait_for()
    assert "shrani spremembe objave" in page.locator(
        "#app-update-notice"
    ).inner_text()
    assert page.locator("input").input_value() == "Unsaved setting"
    assert page.locator("body").get_attribute("data-version") == "first"
    page.get_by_role("button", name="Posodobi").click()
    page.wait_for_function("document.body.dataset.version === 'second'")
    page.close()


def test_edited_form_shows_update_notice_instead_of_staying_stale(installed_app):
    browser, url, state = installed_app
    page = open_installed(browser, url)
    page.locator("input").fill("Reader comment")
    state["version"] = "second"
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator("#app-update-notice").wait_for()
    assert "shrani spremembe obrazca" in page.locator(
        "#app-update-notice"
    ).inner_text()
    assert page.locator("input").input_value() == "Reader comment"
    assert page.locator("body").get_attribute("data-version") == "first"
    page.get_by_role("button", name="Posodobi").click()
    page.wait_for_function("document.body.dataset.version === 'second'")
    page.close()


def test_playback_defers_reload_quietly_until_movie_ends(installed_app):
    browser, url, state = installed_app
    page = open_installed(browser, url)
    page.evaluate("""Object.defineProperty(document.querySelector('video'),
        'paused', {value: false, configurable: true})""")
    state["version"] = "second"
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_timeout(500)
    assert page.locator("body").get_attribute("data-version") == "first"
    assert page.locator("#app-update-notice").count() == 0
    page.evaluate("""const video = document.querySelector('video');
        Object.defineProperty(video, 'paused', {value: true});
        video.dispatchEvent(new Event('ended'));""")
    page.wait_for_function("document.body.dataset.version === 'second'")
    page.close()


def test_iphone_music_playback_offers_explicit_update(installed_app):
    browser, url, state = installed_app
    state["music"] = True
    page = open_installed(browser, url, "ios")
    page.evaluate("""Object.defineProperty(document.querySelector('audio'),
        'paused', {value: false, configurable: true})""")
    state["version"] = "second"
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    notice = page.locator("#app-update-notice")
    notice.wait_for()
    assert "prekine predvajanje glasbe" in notice.inner_text()
    assert page.locator("body").get_attribute("data-version") == "first"
    notice.get_by_role("button", name="Posodobi").click()
    page.wait_for_function("document.body.dataset.version === 'second'")
    page.close()


def test_unchanged_and_offline_keep_page_then_retry_online(installed_app):
    browser, url, state = installed_app
    page = open_installed(browser, url)
    page.evaluate("window.keptDocument = true")
    state["offline"] = True
    state["version"] = "second"
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_timeout(500)
    assert page.evaluate("window.keptDocument") is True
    assert page.locator("#app-update-notice").count() == 0
    state["offline"] = False
    page.evaluate("window.dispatchEvent(new Event('online'))")
    page.wait_for_function("document.body.dataset.version === 'second'")
    page.close()


def test_normal_browser_does_not_check_or_reload(installed_app):
    browser, url, state = installed_app
    page = browser.new_page()
    page.goto(url)
    state["version"] = "second"
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_timeout(500)
    assert state["checks"] == 0
    assert page.locator("body").get_attribute("data-version") == "first"
    page.close()
