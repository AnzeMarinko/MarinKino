"""Use the same content-addressed static release as the Nginx image."""

import hashlib
from pathlib import Path

from flask import jsonify, url_for


def asset_url(filename, **values):
    return url_for("static", filename=filename, **values)


def init_static_assets(app):
    manifest = Path(app.static_folder).parent / "static-version"
    version = (
        manifest.read_text(encoding="ascii").strip()
        if manifest.exists()
        else ""
    )
    app.config["STATIC_ASSET_VERSION"] = version
    # Include templates and server code so HTML-only deployments also refresh.
    digest = hashlib.sha256(version.encode("ascii"))
    root = Path(app.static_folder).parent
    sources = sorted(root.rglob("*.py")) + sorted(
        (root / "templates").rglob("*.html")
    )
    for source in sources:
        digest.update(source.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(source.read_bytes()).digest())
    app.config["APP_VERSION"] = digest.hexdigest() if version else ""
    app.jinja_env.globals["asset_url"] = asset_url

    @app.get("/app-version")
    def app_version():
        response = jsonify(version=app.config["APP_VERSION"])
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.url_defaults
    def version_static_url(endpoint, values):
        filename = values.get("filename")
        if (
            endpoint == "static"
            and version
            and filename
            and not filename.startswith("v/")
        ):
            values["filename"] = f"v/{version}/{filename}"
