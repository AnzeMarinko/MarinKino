"""Admin log access, credential redaction and bounded host diagnostics."""

import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

import pytest
from test_admin_memes_ui import browser as browser_fixture
from test_blog_images import ui as ui_fixture
from test_security_config import security

import admin_log_reader as reader

ui = ui_fixture
browser = browser_fixture
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "admin_log_exporter", ROOT / "scripts/export_admin_logs.py"
)
exporter = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"security_config": security}):
    spec.loader.exec_module(exporter)


def snapshot(path, text="Rclone finished", generated=None):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    document = {
        "generated_at": (generated or datetime.now(timezone.utc)).isoformat(),
        "entries": [
            dict(
                id="rclone-1",
                title="Rclone",
                filename="rclone.log",
                available=True,
                text=f"{timestamp} {text}",
            )
        ],
    }
    path.write_text(json.dumps(document))
    return document


@pytest.fixture
def logs(ui, tmp_path, monkeypatch):
    path = tmp_path / "server.log"
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.write_text(f"{timestamp} Application event\n")
    host = tmp_path / "overview.json"
    snapshot(host)
    monkeypatch.setattr(ui.module, "LOG_FILENAME", str(path))
    monkeypatch.setattr(ui.module, "HOST_SNAPSHOT", host)
    ui.host = host
    ui.log = path
    return ui


def test_admin_selects_read_only_log_and_html_is_escaped(logs):
    snapshot(logs.host, '<script>alert("xss")</script>\nRclone finished')
    response = logs.client.get("/admin/logs?source=rclone-1")
    assert response.status_code == 200
    assert "Rclone finished" in response.text
    assert "&lt;script&gt;" in response.text
    assert '<script>alert("xss")' not in response.text
    assert "Application event" not in response.text
    assert "private, no-store" == response.headers["Cache-Control"]
    assert "noindex" in response.headers["X-Robots-Tag"]
    assert 'value="rclone-1" selected' in response.text


@pytest.mark.parametrize(
    "source", ["../../.env", "/etc/shadow", "unknown", "rclone-9"]
)
def test_query_cannot_select_arbitrary_host_files(logs, source):
    assert (
        logs.client.get(
            "/admin/logs", query_string={"source": source}
        ).status_code
        == 400
    )


@pytest.mark.parametrize("mode", ["member", "anonymous", "preview"])
def test_rejected_users_cannot_trigger_file_reads(logs, monkeypatch, mode):
    if mode == "member":
        logs.app.config["ADMIN"] = False
    elif mode == "anonymous":
        logs.app.config["AUTHENTICATED"] = False
    else:
        with logs.client.session_transaction() as session:
            session["view_as"] = "user"

    def forbidden_read(*args):
        raise AssertionError("Unauthorized log read")

    monkeypatch.setattr(logs.module, "host_snapshot", forbidden_read)
    monkeypatch.setattr(logs.module, "file_entry", forbidden_read)
    assert logs.client.get("/admin/logs?source=rclone-1").status_code in {
        302,
        401,
    }


def test_app_log_and_stale_snapshot_have_clear_fallbacks(logs):
    snapshot(
        logs.host, generated=datetime.now(timezone.utc) - timedelta(minutes=5)
    )
    response = logs.client.get("/admin/logs")
    assert "starejši od treh minut" in response.text
    logs.host.unlink()
    assert "Application event" in logs.client.get("/admin/logs").text
    logs.log.unlink()
    assert (
        "Dnevnik trenutno ni na voljo." in logs.client.get("/admin/logs").text
    )


def test_log_defaults_and_explicit_expansion(logs):
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=4)).isoformat(timespec="seconds")
    recent = now.isoformat(timespec="seconds")
    logs.log.write_text(
        f"{old} OLD EVENT\nold traceback\n"
        + "".join(f"{recent} LOG-{index:03}\n" for index in range(150))
    )
    default = logs.client.get("/admin/logs")
    assert "OLD EVENT" not in default.text
    assert "old traceback" not in default.text
    assert "LOG-049" not in default.text
    assert "LOG-050" in default.text and "LOG-149" in default.text
    expanded = logs.client.get("/admin/logs?lines=200&days=all")
    assert "OLD EVENT" in expanded.text and "old traceback" in expanded.text
    assert "LOG-000" in expanded.text and "LOG-149" in expanded.text
    assert 'lines=200&amp;days=all' in expanded.text
    assert 'value="200" selected' in expanded.text
    assert 'value="all" selected' in expanded.text
    for query in ["lines=201", "lines=-1", "days=30", "days=0"]:
        assert logs.client.get(f"/admin/logs?{query}").status_code == 400


def test_host_log_uses_same_time_and_line_limits(logs):
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=4)).isoformat(timespec="seconds")
    recent = now.isoformat(timespec="seconds")
    snapshot(
        logs.host,
        "\n".join(
            [f"{old} OLD HOST EVENT"]
            + [f"{recent} HOST-{index:03}" for index in range(150)]
        ),
    )
    default = logs.client.get("/admin/logs?source=rclone-1")
    assert "OLD HOST EVENT" not in default.text
    assert "HOST-049" not in default.text
    assert "HOST-050" in default.text and "HOST-149" in default.text
    expanded = logs.client.get(
        "/admin/logs?source=rclone-1&lines=200&days=all"
    )
    assert "OLD HOST EVENT" in expanded.text and "HOST-000" in expanded.text


def test_log_timestamp_formats_and_unknown_dates():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    text = "\n".join([
        "unidentified preamble",
        "2026-12-01 10:00:00 old event",
        "old traceback",
        "2026/12/05 10:00:00 recent event",
        "recent traceback",
        "[2026-12-05T10:00:00+00:00] Rclone event",
        '127.0.0.1 - - [05/Dec/2026:10:00:00 +0000] "GET /"',
        "1:M 05 Dec 2026 10:00:00.123 Redis event",
    ])
    filtered = reader.filter_log_text(text, now=now)
    assert "unidentified preamble" not in filtered
    assert "old event" not in filtered and "old traceback" not in filtered
    assert "recent event" in filtered and "recent traceback" in filtered
    assert "GET /" in filtered and "Redis event" in filtered
    assert "Rclone event" in filtered
    assert "ni mogoče določiti" in reader.filter_log_text(
        "undated event", now=now
    )
    assert (
        reader.filter_log_text("undated event", days=None) == "undated event"
    )


def test_production_and_development_logs_are_separate(tmp_path):
    environment = os.environ.copy()
    environment["MARINKINO_LOG_DIR"] = str(tmp_path)
    source = (
        "import logging; import content_preparation.config; "
        "logging.warning('ZAVRNJENA_PRIJAVA IP: 127.0.0.1 Uporabnik: test'); "
        "logging.info('environment event')"
    )
    for name in ("production", "development"):
        environment["FLASK_ENV"] = name
        subprocess.run(
            [sys.executable, "-c", source],
            env=environment,
            cwd=ROOT / "src",
            check=True,
            capture_output=True,
            text=True,
        )
    production = (tmp_path / "production.log").read_text()
    development = (tmp_path / "development.log").read_text()
    fail2ban = (tmp_path / "server.log").read_text()
    assert "environment event" in production
    assert "environment event" in development
    assert "ZAVRNJENA_PRIJAVA" in fail2ban
    assert fail2ban.count("ZAVRNJENA_PRIJAVA") == 1
    assert "environment event" not in fail2ban


def test_browser_selects_and_refreshes_logs_on_mobile(logs, browser):
    page = browser.page
    for width in [320, 1440]:
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(browser.base + "/admin/logs")
        page.get_by_label("Izberi dnevnik").select_option("rclone-1")
        page.get_by_label("Število vrstic").select_option("200")
        page.get_by_label("Obdobje").select_option("all")
        page.get_by_role("button", name="Prikaži", exact=True).click()
        assert "Rclone finished" in page.locator(".admin-log").inner_text()
        assert page.get_by_label("Izberi dnevnik").input_value() == "rclone-1"
        snapshot(logs.host, "Rclone refreshed")
        page.get_by_role("link", name="Osveži dnevnik").click()
        assert "Rclone refreshed" in page.locator(".admin-log").inner_text()
        assert page.get_by_label("Število vrstic").input_value() == "200"
        assert page.get_by_label("Obdobje").input_value() == "all"
        assert page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth + 1"
        )
        snapshot(logs.host)


def test_redacts_configured_credentials_and_recognizable_secrets():
    secret = "literal value/$+private"
    text = (
        f"{secret}\n{quote(secret, safe='')}\n"
        'GMAIL_TOKEN="mail password with spaces"\n'
        '{"refresh_token": "oauth-value", "password": "password-value"}\n'
        "Authorization: Bearer bearer-value\n"
        "GET /login?token=query-value&key=key-value&code=code-value\n"
        "GET /password/reset/reset-value\n"
        "GET /blog/subscribe/confirm/confirm-value\n"
        "https://user:userinfo-value@example.test/path\n"
        "AGE-SECRET-KEY-1ABC\n"
        "-----BEGIN PRIVATE KEY-----\nkey-value\n-----END PRIVATE KEY-----\n"
        "Ordinary error stays visible"
    )
    sanitized = reader.redact(text, [secret])
    for value in [
        secret,
        quote(secret, safe=""),
        "mail password with spaces",
        "oauth-value",
        "password-value",
        "bearer-value",
        "query-value",
        "key-value",
        "code-value",
        "reset-value",
        "confirm-value",
        "userinfo-value",
        "AGE-SECRET-KEY-1ABC",
    ]:
        assert value not in sanitized
    assert "Ordinary error stays visible" in sanitized


def test_tail_bounds_work_and_never_modifies_file(tmp_path):
    path = tmp_path / "app.log"
    path.write_text(
        "x" * (reader.MAX_LOG_BYTES * 4)
        + "\n"
        + "".join(f"LOG-{index:03}\n" for index in range(300))
    )
    before = path.read_bytes()
    entry = reader.file_entry("app", "App", path)
    assert entry["available"]
    assert "LOG-099" not in entry["text"]
    assert "LOG-100" in entry["text"] and "LOG-299" in entry["text"]
    assert len(entry["text"]) <= reader.MAX_LOG_BYTES
    assert path.read_bytes() == before


def test_files_and_parents_cannot_be_symlinks_or_pipes(tmp_path):
    target = tmp_path / "secret.log"
    target.write_text("DO NOT READ")
    link = tmp_path / "link.log"
    link.symlink_to(target)
    parent = tmp_path / "linked"
    parent.symlink_to(tmp_path, target_is_directory=True)
    pipe = tmp_path / "pipe.log"
    os.mkfifo(pipe)
    for path in [link, parent / "secret.log", pipe]:
        entry = reader.file_entry("app", "App", path)
        assert not entry["available"]
        assert "DO NOT READ" not in entry["text"]


@pytest.mark.parametrize(
    "invalid",
    [
        "[]",
        "not json",
        '{"generated_at":"2026-01-01"}',
        "x" * (reader.MAX_SNAPSHOT_BYTES + 1),
    ],
)
def test_invalid_snapshot_fails_closed(tmp_path, invalid):
    path = tmp_path / "overview.json"
    path.write_text(invalid)
    assert not reader.host_snapshot(path)["entries"]


def test_export_uses_latest_three_rclone_runs_and_hides_credentials(tmp_path):
    directory = tmp_path / "cache/logs/rclone"
    directory.mkdir(parents=True)
    secret = "private-mail-token"
    for index in range(5):
        path = directory / f"rclone_sync_{index}.log"
        path.write_text(f"RUN-{index}\nGMAIL_TOKEN={secret}\n")
        os.utime(path, (100 + index, 100 + index))
    (directory / "rclone_sync_symlink.log").symlink_to(tmp_path / ".env")
    (directory / "other.log").write_text("UNRELATED-SECRET")
    commands = []

    def run(command):
        commands.append(command)
        return f"Host event {secret}", True

    document = exporter.collect(tmp_path, {"GMAIL_TOKEN": secret}, run=run)
    entries = [
        entry
        for entry in document["entries"]
        if entry["id"].startswith("rclone-")
    ]
    assert [entry["filename"] for entry in entries] == [
        f"rclone_sync_{index}.log" for index in [4, 3, 2]
    ]
    assert secret not in json.dumps(document)
    assert "UNRELATED-SECRET" not in json.dumps(document)
    assert all("shell" not in command for command in commands)
    assert any(command[:2] == ["docker", "ps"] for command in commands)
    assert not any("inspect" in command for command in commands)


def test_published_document_is_atomic_and_group_read_only(
    tmp_path, monkeypatch
):
    project = tmp_path / "project"
    project.mkdir()
    (project / ".env").write_text(f"MARINKINO_GID={os.getgid()}\n")
    destination = tmp_path / "host-status/overview.json"
    document = dict(
        generated_at=datetime.now(timezone.utc).isoformat(), entries=[]
    )
    monkeypatch.setattr(exporter, "collect", lambda *args: document)
    exporter.publish(project, destination)
    assert json.loads(destination.read_text()) == document
    assert destination.stat().st_mode & 0o777 == 0o640
    assert destination.parent.stat().st_mode & 0o777 == 0o750


def test_command_output_has_byte_and_time_limits():
    text, success = exporter.command_output(
        [sys.executable, "-c", "print('ok')"]
    )
    assert success and text == "ok"
    text, success = exporter.command_output(
        [sys.executable, "-c", "print('x' * 1000000)"]
    )
    assert not success and len(text) < reader.MAX_LOG_BYTES + 100
    text, success = exporter.command_output(
        [sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.1
    )
    assert not success and "potekel" in text
