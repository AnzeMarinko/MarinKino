"""Welcome redirect and first-login completion using the real route."""

import ast
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import redirect, request, url_for
from flask_login import current_user, login_required
from test_admin_memes_ui import ui as ui_fixture

ui = ui_fixture


@pytest.fixture
def welcome(ui):
    users = {"test-admin": {"first_login": True}}
    save = Mock()
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "src/blueprints/auth_bp.py").read_text())
    view = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "welcome"
    )
    view.decorator_list = []
    namespace = dict(
        users=users,
        current_user=current_user,
        request=request,
        save_users=save,
        redirect=redirect,
        url_for=url_for,
    )
    exec(
        compile(ast.Module(body=[view], type_ignores=[]), "welcome", "exec"),
        namespace,
    )
    ui.app.add_url_rule(
        "/welcome",
        "auth.welcome",
        login_required(namespace["welcome"]),
        methods=["GET", "POST"],
    )
    ui.app.add_url_rule("/", "home", lambda: "Home")
    ui.app.add_url_rule("/login", "auth.login", lambda: "Login")
    ui.app.login_manager.login_view = "auth.login"
    ui.users = users
    ui.save = save
    return ui


def test_welcome_get_and_first_login_post(welcome):
    response = welcome.client.get("/welcome")
    assert response.status_code == 302
    assert response.location == "/"
    assert welcome.users["test-admin"]["first_login"] is True
    welcome.save.assert_not_called()
    response = welcome.client.post(
        "/welcome", data={"csrf_token": "test-csrf"}
    )
    assert response.status_code == 302
    assert response.location == "/"
    assert welcome.users["test-admin"]["first_login"] is False
    welcome.save.assert_called_once()
    welcome.app.config["AUTHENTICATED"] = False
    assert welcome.client.get("/welcome").status_code == 302
