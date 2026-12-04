"""Verify persistent aggregate and privacy-preserving unique blog counts."""

from datetime import datetime, timezone

import fakeredis
import pytest
from redis.exceptions import RedisError
from test_blog_translation import blog as blog_fixture

blog = blog_fixture


def test_blog_views_count_requests_and_unique_hashed_ips(blog, monkeypatch):
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(blog.module, "redis_client", redis)
    client = blog.app.test_client()

    for ip in ("192.0.2.1", "192.0.2.1", "192.0.2.2"):
        response = client.get(
            "/blog/javno", environ_base={"REMOTE_ADDR": ip}
        )
        assert response.status_code == 200

    view_keys = list(redis.scan_iter("blog:views:javno:*"))
    assert len(view_keys) == 1
    assert redis.hget(view_keys[0], "views") == "3"
    assert redis.ttl(view_keys[0]) == -1

    unique_key = "blog:unique:current:javno"
    hashes = redis.smembers(unique_key)
    assert len(hashes) == 2
    assert redis.ttl(unique_key) == -1
    assert "192.0.2.1" not in hashes
    assert "192.0.2.2" not in hashes


@pytest.mark.parametrize(
    "query,cookie,language",
    [
        ("", None, "unknown"),
        ("?lang=en", None, "en"),
        ("?lang=en&_x_tr_tl=de", None, "de"),
        ("?lang=sl", None, "sl"),
        ("?lang=sl-SI", None, "sl"),
        ("?lang=zh-cn", None, "zh-CN"),
        ("?_x_tr_tl=cs", None, "cs"),
        ("?lang=en-us", None, "en-us"),
        ("", "/sl/fr", "fr"),
        ("", "%2Fauto%2Fit", "it"),
        ("?lang=en", "/sl/fr", "en"),
        ("?_x_tr_tl=private-value&lang=de", None, "de"),
        ("?lang=%3Cscript%3E", "/sl/private-value", "unknown"),
    ],
)
def test_language_counts_use_explicit_translation_signals_only(
    blog, monkeypatch, query, cookie, language
):
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(blog.module, "redis_client", redis)
    client = blog.app.test_client()
    if cookie:
        client.set_cookie("googtrans", cookie)
    response = client.get(
        "/blog/javno" + query,
        headers={"Accept-Language": "en-US,en;q=0.9"},
    )
    assert response.status_code == 200
    keys = list(redis.scan_iter("blog:languages:*"))
    today = datetime.now(timezone.utc).date().isoformat()
    assert keys == [f"blog:languages:javno:{today}"]
    assert redis.hgetall(keys[0]) == {language: "1"}
    assert 30 * 86400 < redis.ttl(keys[0]) <= 31 * 86400
    assert redis.hget(f"blog:views:javno:{today}", "views") == "1"


def test_language_counts_exclude_drafts_and_production_admins(
    blog, monkeypatch
):
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(blog.module, "redis_client", redis)
    monkeypatch.setattr(blog.module, "FLASK_ENV", "production")
    client = blog.app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = "admin"
    assert client.get("/blog/javno?lang=en").status_code == 200
    assert list(redis.scan_iter("blog:languages:*")) == []
    with client.session_transaction() as session:
        session["_user_id"] = "member"
    assert client.get("/blog/osnutek?lang=en").status_code == 200
    assert client.get("/blog/missing?lang=en").status_code == 404
    assert list(redis.scan_iter("blog:languages:*")) == []
    assert client.get("/blog/javno?lang=de").status_code == 200
    keys = list(redis.scan_iter("blog:languages:*"))
    assert len(keys) == 1
    assert redis.hgetall(keys[0]) == {"de": "1"}


def test_blog_remains_readable_when_language_statistics_unavailable(
    blog, monkeypatch
):
    pipeline = blog.module.redis_client.pipeline.return_value
    pipeline.execute.side_effect = RedisError("Unavailable")
    assert blog.app.test_client().get("/blog/javno?lang=en").status_code == 200
