"""Synthetic fixtures for the administrator's genealogy panel."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, render_template
from jinja2 import ChoiceLoader, DictLoader

from test_admin_memes_ui import browser as browser_fixture
from test_blog_images import ui as ui_fixture
from test_security_config import security

from admin_log_reader import genealogy_backups

ui = ui_fixture
browser = browser_fixture


def test_backup_snapshot(tmp_path):
    path = tmp_path / "overview.json"
    now = datetime.now(timezone.utc)
    row = dict(time="2020-07-01 23:00", ok=False, extra="private")
    doc = dict(generated_at=now.isoformat(), rodovnik_backups=[row])
    path.write_text(json.dumps(doc))
    assert genealogy_backups(path) == [
        dict(time="02. 07. 2020 · 01:00", ok=False, late=True)
    ]
    for bad in (
        dict(generated_at=(now - timedelta(minutes=5)).isoformat()),
        dict(rodovnik_backups=[dict(row, ok="false")]),
        dict(rodovnik_backups=[row] * 31),
    ):
        path.write_text(json.dumps(doc | bad))
        assert not genealogy_backups(path)


def render_panel(**values):
    root = Path(__file__).resolve().parents[1] / "src"
    app = Flask(__name__, template_folder=str(root / "templates"))
    base = '<!doctype html><meta charset="utf-8">{% block content %}{% endblock %}'
    app.jinja_loader = ChoiceLoader(
        [DictLoader({"base.html": base}), app.jinja_loader]
    )
    account = dict(
        admin=False,
        active=True,
        grant=True,
        rodovnik=True,
        suspended=False,
        closure=None,
    )
    context = dict(
        csrf_token=lambda: "test-token",
        site_enabled=True,
        members=[
            dict(account, uid="a", name="Ana"),
            dict(account, uid="b", name="Žiga", suspended=True),
            dict(account, uid="c", name="Root", admin=True),
        ],
        state=dict(open=True, version=3),
        can_close=True,
        operations=None,
        backups=[],
        health=None,
        impact=None,
        focus=None,
        job_labels={"tree_backup": "Varnostna kopija"},
    )
    with app.test_request_context("/admin/rodovnik"):
        return render_template("site_admin.html", **(context | values))


def test_account_forms_and_missing_measurements():
    page = render_panel()
    assert "Root" not in page
    assert 'form="rights-b"' in page and 'id="rights-b"' in page
    assert "podatki rodovnika trenutno" in page.lower()
    assert "niso na voljo ali so zastareli" in page
    assert 'value="start"' not in page
    for locked in (True, False):
        impact = dict(locked=locked, trees=[], impact="verified")
        page = render_panel(focus="Žiga", impact=impact)
        assert ('value="start"' in page) is not locked
        assert 'value="start"' not in render_panel(
            focus="Žiga", impact=impact, can_close=False
        )


def dashboard():
    sample = dict(
        day="2026-01-02",
        jobs=0,
        failed=0,
        mean_seconds=None,
        seconds=0,
        stored=1024,
        active=1,
        trees=2,
        people=45,
        readings=0,
    )
    operations = dict(
        depth=1,
        worker="deluje",
        free=10240000000,
        fresh=True,
        system_failures=0,
        jobs=[dict(id="xyz", kind="tree_backup", status="waiting")],
        stats=[
            sample,
            dict(
                sample,
                day="2026-01-01",
                jobs=5,
                failed=1,
                mean_seconds=2.0,
                seconds=10,
            ),
        ],
    )
    return render_panel(
        operations=operations,
        backups=[
            dict(
                ok=i != 15, late=False, time=f"{i:02}. 01. 2026 · 03:00"
            )
            for i in range(1, 31)
        ],
    )


def test_graph_and_queue():
    page = dashboard()
    assert "Od tega neuspešne · 1" in page and "Uspešni · 29" in page
    assert "Varnostna kopija · čaka" in page
    assert 'name="job" value="xyz"' in page
    assert 'value="pause"' in page and 'value="resume"' not in page
    assert page.index("01. 01. 2026") < page.index("02. 01. 2026")


def test_browser_rights_stay_with_account_after_filtering(browser):
    page = browser.page
    page.route(
        "**/admin/rodovnik",
        lambda route: route.fulfill(
            body=dashboard(), content_type="text/html; charset=utf-8"
        ),
    )
    page.goto(browser.base + "/admin/rodovnik")
    for width in (320, 768, 1280):
        page.set_viewport_size(dict(width=width, height=800))
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )
    group = page.locator(".rd-accounts th[scope=colgroup]")
    assert group.inner_text() == "Dostop"
    assert group.get_attribute("colspan") == "2"
    assert page.locator(".rd-accounts thead tr:last-child th").all_inner_texts() == [
        "MarinKino", "Rodovnik"
    ]
    page.locator("#rd-search").fill("žig")
    assert (
        page.locator("tbody[data-state]:visible th").inner_text()
        == "Žiga"
    )
    page.locator("#rd-state").select_option(label="Aktiven")
    assert page.locator("#rd-empty").is_visible()
    page.locator("#rd-search").fill("")
    assert (
        page.locator("tbody[data-state]:visible th").inner_text()
        == "Ana"
    )
    assert page.get_by_label("Dostop: MarinKino · Ana").is_checked()
    page.get_by_label("Dostop: Rodovnik · Ana").uncheck()
    page.get_by_label("Začasno ustavi račun · Ana").check()
    assert page.locator("#rights-a").evaluate(
        "form => Object.fromEntries(new FormData(form))"
    ) == dict(
        uid="a",
        csrf_token="test-token",
        access_form="1",
        additional="on",
        suspended="on",
    )


def test_restricted_audience_marks_only_the_designated_account():
    page = render_panel(state=dict(open=False, version=3, trial_uid="a"))
    assert "Skrbniki in testni račun" in page
    assert "Ana · Testni račun" in page
    assert "Žiga · Testni račun" not in page
    assert "samo za skrbnike" not in page
