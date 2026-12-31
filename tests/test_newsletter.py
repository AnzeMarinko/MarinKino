"""Access-specific campaign content, without sending mail."""

import pytest
from flask import Flask, render_template

import newsletter


@pytest.mark.parametrize(
    "trees,kino,version",
    [
        (True, True, "both"),
        (True, False, "tree"),
        (False, True, "kino"),
        (False, False, "site"),
    ],
)
def test_new_year_editions(trees, kino, version):
    from pathlib import Path

    row = {"grants": {"rodovnik": trees, "additional": kino}}
    assert newsletter.edition(row, {"open": True}) == version
    content = newsletter.content(version, "https://example.test")
    templates = Path(newsletter.__file__).parent / "templates"
    app = Flask(__name__, template_folder=str(templates))
    with app.test_request_context():
        html = render_template(
            "mail_newsletters/new_year_2027.html",
            **content,
            mail_base_url="https://example.test",
            account_mail=True,
            is_for_mail=True,
            invite={"brand": "Rodovnik" if trees else "anzemarinko.si"},
        )
    for body in (html, content["text"]):
        assert ("Opravičujem" in body) == trees
        assert ("Rodovnik" in body) == trees
        assert ("MarinKino" in body) == kino
        meme = "/newsletter_image/file/2026_januar/meme.jpg"
        assert (meme in body) == kino
        assert "obilo blagoslova" in body and "2027" in body
        if kino:
            assert body.index(meme) < body.index("obilo blagoslova")
