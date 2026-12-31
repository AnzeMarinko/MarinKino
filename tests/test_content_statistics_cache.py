"""Cache freshness and bounded statistics preserve visible data."""

import json
import os
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import fakeredis
import pytest
from flask import Flask, render_template

import admin_statistics
import blog_content


@pytest.fixture(autouse=True)
def clear_content_cache():
    blog_content._read_posts.cache_clear()
    blog_content.render_post_content.cache_clear()
    yield
    blog_content._read_posts.cache_clear()
    blog_content.render_post_content.cache_clear()


def test_atomic_replacement_is_visible_and_cached_posts_cannot_be_mutated(
    tmp_path,
):
    target = tmp_path / "posts.json"
    target.write_text('{"post":{"title":"old","images":[]}}')
    original = target.stat()
    loaded = blog_content.load_posts(target)
    loaded["post"]["images"].append("request-only.jpg")
    assert blog_content.load_posts(target)["post"]["images"] == []

    replacement = tmp_path / "replacement.json"
    replacement.write_text('{"post":{"title":"new","images":[]}}')
    os.utime(
        replacement, ns=(original.st_atime_ns, original.st_mtime_ns)
    )
    os.replace(replacement, target)
    assert blog_content.load_posts(target)["post"]["title"] == "new"


def test_cached_missing_file_becomes_visible_when_created(tmp_path):
    target = tmp_path / "posts.json"
    assert blog_content.load_posts(target) == {}
    target.write_text('{"post":{"title":"published"}}')
    assert blog_content.load_posts(target)["post"]["title"] == "published"


def test_cached_markdown_retains_formatting_without_executable_html():
    content = (
        "**Readable** <script>alert(1)</script> "
        '<img src="https://example.com/x.jpg" onerror="alert(2)"> '
        '<a href="javascript:alert(3)">link</a>'
    )
    first = blog_content.render_post_content(content)
    assert "<strong>Readable</strong>" in first
    assert "https://example.com/x.jpg" in first
    assert "<script" not in first
    assert "onerror" not in first
    assert "javascript:" not in first
    assert blog_content.render_post_content(content) == first


def test_statistics_aggregate_all_retained_views_and_private_views(
    monkeypatch,
):
    redis = fakeredis.FakeRedis(decode_responses=True)
    posts = {
        "one": {"title": "First", "created_at": "2026-11-01T10:00:00"},
        "two": {"title": "Second", "created_at": "2026-11-02T10:00:00"},
    }
    redis.hset("blog:views:one:2026-11-05", mapping={"192.0.2.1": 2})
    redis.hset("blog:views:two:2026-11-05", mapping={"views": 3})
    old_day = "blog:views:one:2025-01-01"
    redis.hset(old_day, mapping={"192.0.2.1": 900})
    redis.set("blog:unique:exact-start", "2026-11-06")
    redis.sadd(
        "blog:unique:current:one",
        "digest-one",
        "digest-two",
        "digest-three",
    )
    redis.sadd("blog:unique:current:two", "digest-four")
    redis.hset(
        "stats:daily:2026-11-05:reader:200 OK",
        mapping={"GET /blog/<post_id>": 5},
    )
    read_keys = []
    make_pipeline = redis.pipeline

    def tracked_pipeline(*args, **kwargs):
        pipe = make_pipeline(*args, **kwargs)
        read_hash = pipe.hgetall

        def tracked_hash(key):
            read_keys.append(key)
            return read_hash(key)

        pipe.hgetall = tracked_hash
        return pipe

    scans = Mock(wraps=redis.scan_iter)
    monkeypatch.setattr(redis, "scan_iter", scans)
    monkeypatch.setattr(redis, "pipeline", tracked_pipeline)
    monkeypatch.setattr(
        redis, "keys", Mock(side_effect=AssertionError("blocking KEYS"))
    )
    result = admin_statistics.collect_statistics(
        redis, posts, date(2026, 11, 6)
    )
    assert result["total_blog_views"] == 905
    assert result["blog_views_daily"] == {
        "2025-01-01": 900,
        "2026-11-05": 5,
    }
    assert result["blog_stats"][0]["views"] == 902
    assert result["blog_stats"][0]["views_last_30_days"] == 2
    assert result["blog_posts_daily"]["one"]["views"] == {
        "2025-01-01": 900,
        "2026-11-05": 2,
    }
    assert result["blog_stats"][1]["views"] == 3
    assert result["blog_stats"][1]["views_last_30_days"] == 3
    assert result["users"] == ["reader"]
    assert "192.0.2.1" not in json.dumps(result)
    assert old_day in read_keys
    assert result["blog_stats"][0]["unique_views"] == 815
    assert result["blog_stats"][1]["unique_views"] == 4
    assert sum(
        call.args[0] == "blog:views:*" for call in scans.call_args_list
    ) == 1


def test_statistics_cache_refreshes_after_ttl_and_preserves_snapshot(
    monkeypatch,
):
    redis = fakeredis.FakeRedis(decode_responses=True)
    posts = {"one": {"title": "First", "created_at": "2026-11-01"}}
    key = "blog:views:one:2026-11-05"
    redis.hset(key, mapping={"views": 2})
    clock = Mock(return_value=100)
    monkeypatch.setattr(admin_statistics, "monotonic", clock)
    cache = admin_statistics.AdminStatistics(redis)
    first = cache.snapshot(posts, date(2026, 11, 6))
    first["blog_stats"][0]["title"] = "request-only title"
    redis.hincrby(key, "views", 1)
    cached = cache.snapshot(posts, date(2026, 11, 6))
    assert cached["total_blog_views"] == 2
    assert cached["blog_stats"][0]["title"] == "First"
    clock.return_value = 131
    assert cache.snapshot(posts, date(2026, 11, 6))["total_blog_views"] == 3
    posts["one"]["title"] = "Updated title"
    assert (
        cache.snapshot(posts, date(2026, 11, 6))["blog_stats"][0]["title"]
        == "Updated title"
    )


def test_blog_languages_count_exact_30_day_window_and_render_shares():
    redis = fakeredis.FakeRedis(decode_responses=True)
    posts = {
        "one": {"title": "First", "created_at": "2026-10-01"},
        "two": {"title": "Second", "created_at": "2026-10-02"},
    }
    for key, counts in [
        ("blog:languages:one:2026-11-06", {"unknown": 4, "en": 3, "de": 1}),
        ("blog:languages:one:2026-10-08", {"sl": 2}),
        ("blog:languages:two:2026-11-05", {"cs": 2}),
        ("blog:languages:one:2026-10-07", {"en": 100}),
        ("blog:languages:one:2026-11-07", {"en": 100}),
        ("blog:languages:deleted:2026-11-06", {"en": 100}),
    ]:
        redis.hset(key, mapping=counts)
    summary = admin_statistics.collect_statistics(
        redis, posts, date(2026, 11, 6)
    )["blog_language_stats"]
    assert summary["total"] == 12
    assert summary["translated"] == 6
    assert summary["percentage"] == 50
    rows = {row["code"]: row for row in summary["rows"]}
    assert rows["unknown"]["views"] == 4
    assert rows["unknown"]["percentage"] == pytest.approx(100 / 3)
    assert rows["en"]["name"] == "English"
    assert rows["en"]["percentage"] == 25
    assert rows["cs"]["name"] == "CS"
    app = Flask(
        __name__,
        template_folder=str(
            Path(__file__).resolve().parents[1] / "src/templates"
        ),
    )
    with app.app_context():
        html = render_template(
            "partials/blog_language_stats.html", blog_language_stats=summary
        )
        empty = render_template("partials/blog_language_stats.html")
    assert "50.0 %" in html
    assert "English" in html
    assert "25.0 %" in html
    assert "Brez zaznanega jezika prevoda" in html
    assert "Podatkov o jezikih še ni" in empty
    assert "0.0 %" in empty


def test_blog_language_measurement_does_not_guess_historical_languages():
    redis = fakeredis.FakeRedis(decode_responses=True)
    posts = {"one": {"title": "First", "created_at": "2026-10-01"}}
    redis.hset("blog:views:one:2026-11-06", mapping={"views": 1000})
    summary = admin_statistics.collect_statistics(
        redis, posts, date(2026, 11, 6)
    )["blog_language_stats"]
    assert summary == {
        "total": 0, "translated": 0, "percentage": 0, "rows": []
    }


def test_dashboard_omits_internal_rodovnik_checks_before_ranking():
    redis = fakeredis.FakeRedis(decode_responses=True)
    checks = {
        "GET /_internal/rodovnik/session": 3442,
        "GET /_internal/rodovnik/accounts": 43871,
        "POST /_internal/rodovnik/notify": 120,
        "HEAD /_internal": 3,
        "GET /rodovnik/_internal/queue?test=1": 10,
        "/_internal/other": 5,
    }
    mixed = {**checks, "GET /rodovnik/": 4}
    redis.hset("stats:daily:2026-11-05:reader:200 OK", mapping=mixed)
    redis.hset("stats:daily:2026-11-05:service:200 OK", mapping=checks)
    redis.hset("stats:monthly:2026-11", mapping=mixed)
    redis.hset("stats:monthly:2026-10", mapping=checks)
    result = admin_statistics.collect_statistics(redis, {}, date(2026, 11, 6))
    assert result["users"] == ["reader"]
    assert result["access_stats_users"] == {
        "2xx": {
            "2026-11-05": {
                "reader": {"routes": "4x GET /rodovnik/", "count": 4}
            }
        }
    }
    assert result["access_stats_monthly"] == {"2026-11": {"/rodovnik/": 4}}
    assert redis.hlen("stats:monthly:2026-11") == len(mixed)
