import hashlib
import json
import logging
import os
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import requests
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user
from redis.exceptions import RedisError

from blog_content import load_posts, render_post_content
from blog_i18n import BLOG_LANGUAGES, messages, normalize_language
from blog_images import image_sources, post_gallery
from blog_translation import requested_translation_language, translate_url
from blog_unique import blog_ip_digest
from mail_jobs import queue_mail
from security_storage import atomic_write_json, serialized_json
from utils import (
    FLASK_ENV,
    load_blog_subscribers,
    redis_client,
    safe_path,
    save_blog_subscribers,
    users,
)

log = logging.getLogger(__name__)

blog_bp = Blueprint("blog", __name__)

BLOG_DATA_FILE = os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "blog_posts.json"
)
SUBSCRIBERS_FILE = os.path.join(
    os.path.dirname(BLOG_DATA_FILE), "blog_subscribers.json"
)
SUBSCRIPTION_TOKEN_TTL = 24 * 60 * 60
SUBSCRIPTION_IP_LIMIT = 5
SUBSCRIPTION_EMAIL_LIMIT = 3
SUBSCRIPTION_LIMIT_TTL = 60 * 60
TURNSTILE_VERIFY_URL = (
    "https://challenges.cloudflare.com/turnstile/v0/siteverify"
)


@blog_bp.context_processor
def blog_language_context():
    language = normalize_language(request.args.get("lang"))
    subscription_url = (public_base_url() or "") + url_for(
        "blog.blog_subscription_form", lang=language
    )
    return {
        "blog_image_sources": image_sources,
        "blog_languages": BLOG_LANGUAGES,
        "blog_language": language,
        "blog_copy": messages(language),
        "subscription_url": subscription_url,
        # Google rewrites href attributes. An opaque value lets our click
        # handler open the native form with its own session and CSRF token.
        "subscription_url_encoded": quote(subscription_url, safe=""),
    }


def masked_email(email):
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "<invalid>"


def load_blog_posts():
    return load_posts(BLOG_DATA_FILE)


def save_blog_posts(posts):
    atomic_write_json(BLOG_DATA_FILE, posts)


def blog_timestamp(blog):
    timestamp = (
        blog.get("published_at") or blog.get("created_at", "")
    ).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(timestamp)
    except Exception:
        return datetime.now(timezone.utc)


def redirect_public_blog():
    # Keep search, pagination, translations and signed-in navigation intact.
    if (
        request.endpoint == "blog.blog_list"
        and not request.query_string
        and not current_user.is_authenticated
    ):
        response = redirect(url_for("home"), code=301)
        response.headers["Cache-Control"] = "private, no-store"
        return response


@blog_bp.route("/blog")
def blog_list():
    posts = load_blog_posts()
    # Filter published posts for non-admin users
    from flask import session

    if not (
        current_user.is_authenticated
        and current_user.is_admin
        and session.get("view_as") not in {"user", "restricted", "anonymous"}
    ):
        posts = {k: v for k, v in posts.items() if v.get("published", False)}
    # Sort by date descending
    sorted_posts = sorted(posts.values(), key=blog_timestamp, reverse=True)

    # Format dates
    for post in sorted_posts:
        post["created_at_display"] = blog_timestamp(post).strftime(
            "%d. %m. %Y"
        )

    query = request.args.get("q", "").strip()

    def normalize(value):
        return "".join(
            char
            for char in unicodedata.normalize("NFD", str(value))
            if not unicodedata.combining(char)
        ).casefold()

    terms = normalize(query).split()
    matching_posts = [
        post
        for post in sorted_posts
        if all(
            term
            in normalize(
                f"{post.get('title', '')} "
                f"{post.get('seo_description') or post.get('excerpt', '')}"
            )
            for term in terms
        )
    ]
    per_page = 12
    total = len(matching_posts)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(request.args.get("page", 1, type=int), total_pages))
    start = (page - 1) * per_page
    context = dict(
        posts=matching_posts[start : start + per_page],
        blog_index=sorted_posts,
        query=query,
        page=page,
        total=total,
        total_pages=total_pages,
        page_numbers=sorted(
            {
                1,
                total_pages,
                *range(max(1, page - 2), min(total_pages, page + 2) + 1),
            }
        ),
        first_result=start + 1 if total else 0,
        last_result=min(start + per_page, total),
        pagetitle="Sončnice",
        blog_view="blog",
        blog_translation_urls=blog_translation_urls(),
        turnstile_site_key=os.getenv("TURNSTILE_SITE_KEY"),
    )
    # The home route runs outside the blog blueprint.
    if request.endpoint == "home":
        context.update(blog_language_context())
    template = (
        "partials/blog_results.html"
        if request.args.get("partial") == "1"
        else "blog_list.html"
    )
    return render_template(template, **context)


@blog_bp.route("/blog/pogoji-uporabe")
def blog_terms():
    return render_template(
        "blog_legal.html",
        legal_page="terms",
        pagetitle="Pogoji uporabe",
        blog_view="blog",
        blog_translation_urls=blog_translation_urls(),
    )


@blog_bp.route("/blog/politika-zasebnosti")
def blog_privacy():
    return render_template(
        "blog_legal.html",
        legal_page="privacy",
        pagetitle="Politika zasebnosti",
        blog_view="blog",
        blog_translation_urls=blog_translation_urls(),
    )


def verify_turnstile(token):
    secret = os.getenv("TURNSTILE_SECRET_KEY")
    if not secret:
        verified = FLASK_ENV in {"development", "testing"}
        log.debug("Turnstile: secret_missing verified=%s", verified)
        return verified
    if not token:
        log.debug("Turnstile: token_missing")
        return False

    try:
        response = requests.post(
            TURNSTILE_VERIFY_URL,
            data={
                "secret": secret,
                "response": token,
                "remoteip": request.remote_addr,
            },
            timeout=5,
        )
        result = response.json()
        expected_hostname = os.getenv("TURNSTILE_HOSTNAME")
        verified = (
            response.ok
            and result.get("success", False)
            and result.get("action") == "blog_subscribe"
            and (
                not expected_hostname
                or result.get("hostname") == expected_hostname
            )
        )
        log.debug(
            "Turnstile: http_status=%s success=%s action=%s "
            "hostname=%s verified=%s",
            response.status_code,
            result.get("success", False),
            result.get("action"),
            result.get("hostname"),
            verified,
        )
        return verified
    except (requests.RequestException, ValueError):
        log.exception("Napaka pri preverjanju Cloudflare Turnstile")
        return False


def notify_admins_about_subscriber(email, queued_subscription=False):
    admin_emails = []
    for username, data in users.items():
        if data.get("is_admin"):
            admin_emails += data.get("emails", [])
    if not admin_emails:
        admin_emails = [os.getenv("GMAIL_USERNAME")]
    if not queued_subscription:
        queue_mail(
            to=admin_emails,
            subject=f"Nov potrjen naročnik na blog: {email}",
            text=(
                f"Nov potrjen naročnik na blog: {email}\nStran: {request.host_url}"
            ),
            html=render_template(
                "mail_notification.html",
                notification_title="Nov potrjen naročnik na blog",
                notification_fields=[
                    ("E-pošta", email),
                    ("Stran", request.host_url),
                ],
                mail_base_url=public_base_url()
                or request.host_url.rstrip("/"),
            ),
            batch_id="new_subscriber",
        )
    else:
        queue_mail(
            to=admin_emails,
            subject=f"Nov potencialen naročnik na blog: {email}",
            text=(
                f"Nov potencialen naročnik na blog: {email}\nStran: {request.host_url}"
            ),
            html=render_template(
                "mail_notification.html",
                notification_title="Nov potencialen naročnik na blog",
                notification_fields=[
                    ("E-pošta", email),
                    ("Stran", request.host_url),
                ],
                mail_base_url=public_base_url()
                or request.host_url.rstrip("/"),
            ),
            batch_id="potential_subscriber",
        )


def subscription_rate_limited(email):
    client_ip = request.remote_addr or "unknown"
    ip_hash = hashlib.sha256(client_ip.encode()).hexdigest()
    email_hash = hashlib.sha256(email.encode()).hexdigest()
    keys = [
        f"blog:subscribe:ip:{ip_hash}",
        f"blog:subscribe:email:{email_hash}",
    ]
    counts = [redis_client.incr(key) for key in keys]
    for key in keys:
        if counts[keys.index(key)] == 1:
            redis_client.expire(key, SUBSCRIPTION_LIMIT_TTL)
    limited = (
        counts[0] > SUBSCRIPTION_IP_LIMIT
        or counts[1] > SUBSCRIPTION_EMAIL_LIMIT
    )
    log.debug(
        "Subscription rate limit: ip_count=%s email_count=%s limited=%s",
        counts[0],
        counts[1],
        limited,
    )
    return limited


def public_base_url():
    configured_url = os.getenv("PUBLIC_BASE_URL")
    if configured_url:
        return configured_url.rstrip("/")
    domain = os.getenv("WWW_DOMAIN")
    if domain:
        return f"https://{domain}"
    if FLASK_ENV != "production":
        return request.host_url.rstrip("/")
    return None


def blog_translation_urls():
    """Link only the current public page, without queries or session data."""
    base_url = public_base_url()
    if not base_url:
        return {}
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return {}

    source_url = base_url + url_for(
        request.endpoint, **(request.view_args or {})
    )
    links = {"sl": source_url}
    for language in BLOG_LANGUAGES:
        if language != "sl":
            links[language] = translate_url(source_url, language)
    return links


def subscription_redirect(language):
    response = redirect(url_for("blog.blog_subscription_form", lang=language))
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@blog_bp.get("/blog/subscribe")
def blog_subscription_form():
    language = normalize_language(request.args.get("lang"))
    base_url = public_base_url() or request.host_url.rstrip("/")
    response = make_response(
        render_template(
            "blog_subscribe.html",
            language=language,
            copy=messages(language),
            direction=BLOG_LANGUAGES[language]["direction"],
            blog_url=translate_url(
                base_url + url_for("blog.blog_list"), language
            ),
            terms_url=translate_url(
                base_url + url_for("blog.blog_terms"), language
            ),
            privacy_url=translate_url(
                base_url + url_for("blog.blog_privacy"), language
            ),
            turnstile_site_key=os.getenv("TURNSTILE_SITE_KEY"),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@blog_bp.route("/blog/subscribe", methods=["POST"])
def blog_subscribe():
    language = normalize_language(request.form.get("language"))
    copy = messages(language)
    if request.form.get("website"):
        log.debug("Subscription rejected: honeypot_filled")
        return subscription_redirect(language)

    if request.form.get("terms_accepted") != "yes":
        log.debug("Subscription rejected: terms_not_accepted")
        flash(copy["terms_required"], "error")
        return subscription_redirect(language)

    turnstile_token = request.form.get("cf-turnstile-response")
    if not verify_turnstile(turnstile_token):
        log.warning("Subscription rejected: turnstile_failed")
        flash(copy["verify_failed"], "error")
        return subscription_redirect(language)

    raw_email = request.form.get("email")
    email = raw_email.strip().casefold() if raw_email else ""
    if (
        not email
        or len(email) > 254
        or email.count("@") != 1
        or any(char.isspace() for char in email)
    ):
        flash(copy["invalid_email"], "error")
        return subscription_redirect(language)
    if subscription_rate_limited(email):
        flash(copy["retry_later"], "error")
        return subscription_redirect(language)
    subs = load_blog_subscribers()
    existing = next((sub for sub in subs if sub["email"] == email), None)
    spam_domains = {"immenseignite.info", "mail.ru"}
    if (
        existing
        and existing["language"] == language
        or email.rsplit("@", 1)[-1] in spam_domains
    ):
        flash(copy["generic_success"], "confirmation_pending")
        return subscription_redirect(language)

    base_url = public_base_url()
    if not base_url:
        log.error("PUBLIC_BASE_URL or WWW_DOMAIN must be configured")
        flash(copy["unavailable"], "error")
        return subscription_redirect(language)

    token = secrets.token_urlsafe(32)
    pending_key = f"blog:subscription:pending:{token}"
    redis_client.setex(
        pending_key,
        SUBSCRIPTION_TOKEN_TTL,
        json.dumps({"email": email, "language": language}),
    )
    # Confirmation tokens always stay on our origin, never in Google URLs.
    confirmation_url = base_url + url_for(
        "blog.blog_confirm_subscription", token=token, lang=language
    )
    try:
        queue_mail(
            to=email,
            subject=copy["confirmation_subject"],
            text=(
                f"{copy['confirmation_intro']}\n\n"
                f"{copy['confirmation_instruction']}\n{confirmation_url}\n\n"
                f"{copy['expires']}\n\n{copy['confirmation_ignore']}"
                + (
                    f"\n\n{copy['automatic_notice']}"
                    if language != "sl"
                    else ""
                )
            ),
            html=render_template(
                "mail_blog_subscription_confirmation.html",
                confirmation_url=confirmation_url,
                blog_url=translate_url(
                    base_url + url_for("blog.blog_list"), language
                ),
                mail_copy=copy,
                mail_language=language,
                mail_direction=BLOG_LANGUAGES[language]["direction"],
                domain=urlsplit(base_url).netloc,
                mail_base_url=base_url,
                is_for_mail=True,
            ),
            batch_id="subscriber_confirmation",
            blog=True,
        )
        log.info("Subscription confirmation queued: %s", masked_email(email))
        try:
            notify_admins_about_subscriber(email, queued_subscription=True)
        except Exception:
            log.exception("Napaka pri pošiljanju namere o novem naročniku")
    except Exception:
        redis_client.delete(pending_key)
        log.exception("Napaka pri pošiljanju potrditve naročnine")
        flash(copy["mail_failed"], "error")
        return subscription_redirect(language)

    flash(copy["check_email"], "confirmation_pending")
    return subscription_redirect(language)


@blog_bp.route("/blog/subscribe/confirm/<token>")
@serialized_json(lambda: SUBSCRIBERS_FILE)
def blog_confirm_subscription(token):
    pending = redis_client.getdel(f"blog:subscription:pending:{token}")
    language = normalize_language(request.args.get("lang"))
    if not pending:
        flash(messages(language)["invalid_token"], "error")
        return subscription_redirect(language)

    # Links issued before language support stored only the email address.
    if isinstance(pending, bytes):
        pending = pending.decode("utf-8")
    try:
        record = json.loads(pending)
    except (ValueError, TypeError):
        record = {"email": pending, "language": "sl"}
    if not isinstance(record, dict) or not isinstance(
        record.get("email"), str
    ):
        flash(messages(language)["invalid_token"], "error")
        return subscription_redirect(language)
    email = record["email"].strip().casefold()
    language = normalize_language(record.get("language"))
    subs = load_blog_subscribers()
    existing = next((sub for sub in subs if sub["email"] == email), None)
    if existing:
        # A preference change requires the same email ownership confirmation.
        existing["language"] = language
    else:
        subs.append({"email": email, "language": language})
    save_blog_subscribers(subs)
    if not existing:
        log.info("Subscription confirmed: %s", masked_email(email))
        try:
            notify_admins_about_subscriber(email)
        except Exception:
            log.exception("Napaka pri pošiljanju obvestila o novem naročniku")

    flash(messages(language)["confirmed"], "success")
    return subscription_redirect(language)


@blog_bp.route("/blog/<post_id>")
def blog_post(post_id):
    posts = load_blog_posts()
    post = posts.get(post_id)
    if not post:
        abort(404)

    from flask import g

    if not post.get("published", False) and (
        not current_user.is_authenticated
        or g.get("restricted")
        or g.get("as_guest")
    ):
        return (
            render_template(
                "blog_in_preparation.html",
                pagetitle="Zapis je še v pripravi",
                blog_view="blog",
            ),
            200,
        )

    post["images"] = post_gallery(post)
    post["image"] = post["images"][0]["filename"] if post["images"] else None
    post["image_desc"] = (
        post["images"][0]["description"] if post["images"] else ""
    )

    # Members can preview drafts by URL; only admins see them in the list.

    # Render Markdown content
    post["content_html"] = render_post_content(post.get("content", ""))

    # Format dates
    post["created_at_display"] = blog_timestamp(post).strftime("%d. %m. %Y")

    if (
        not current_user.is_authenticated
        or not current_user.is_admin
        or FLASK_ENV != "production"
    ):
        # Increment view count
        today = datetime.now(timezone.utc).date().isoformat()
        key = f"blog:views:{post_id}:{today}"
        try:
            pipeline = redis_client.pipeline()
            pipeline.hincrby(key, "views", 1)
            if post.get("published", False):
                language_key = f"blog:languages:{post_id}:{today}"
                language = requested_translation_language(
                    request.args, request.cookies
                )
                pipeline.hincrby(language_key, language, 1)
                pipeline.expire(language_key, 31 * 86400)
            client_ip = request.remote_addr
            if client_ip:
                try:
                    digest = blog_ip_digest(current_app.secret_key, client_ip)
                except ValueError:
                    log.warning("Blog unique IP unavailable")
                else:
                    pipeline.sadd(f"blog:unique:current:{post_id}", digest)
            pipeline.execute()
        except RedisError:
            log.warning("Blog statistics unavailable")

    og_image = None
    if post.get("image"):
        og_image = post["image"]
        domain = os.getenv("WWW_DOMAIN")
        og_image = f"https://{domain}/blog/image/{og_image}"

    return render_template(
        "blog_post.html",
        post=post,
        related_posts=sorted(
            (
                item
                for key, item in posts.items()
                if key != post_id and item.get("published", False)
            ),
            key=blog_timestamp,
            reverse=True,
        )[:3],
        pagetitle=post.get("title", "Sončnice"),
        blog_view="blog",
        blog_translation_urls=(
            blog_translation_urls() if post.get("published", False) else {}
        ),
        og_image=og_image,
        og_url=request.url,
        og_title=post.get("title"),
        og_description=post.get("seo_description")
        or post.get("excerpt")
        or post.get("subtitle"),
    )


@blog_bp.route("/blog/image/<file_name>")
def blog_image_file(file_name):
    from flask import g

    if "site_internal" in current_app.blueprints and (
        not current_user.is_authenticated
        or g.get("restricted")
        or g.get("as_guest")
    ):
        names = set()
        for post in load_blog_posts().values():
            if post.get("published"):
                for image in post_gallery(post):
                    names.update([image["filename"], image.get("thumbnail")])
                names.update(
                    re.findall(
                        r"""/blog/image/([^\s)"'<>]+)""",
                        post.get("content", ""),
                    )
                )
        if file_name not in names and not any(
            variant["filename"] == file_name
            for name in names
            if name
            for variant in image_sources(name)["srcset"]
        ):
            abort(404)
    mimetype = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(os.path.splitext(file_name)[1].lower())
    if mimetype is None:
        abort(404)
    try:
        _ = safe_path("data/blog_images", file_name)
        if not os.path.exists(os.path.join("data/blog_images", file_name)):
            abort(404)
    except ValueError:
        abort(404)
    if FLASK_ENV == "production":
        response = make_response()
        safe_filename = quote(file_name, safe="/")
        if not safe_filename.startswith("/"):
            safe_filename = "/" + safe_filename
        response.headers["X-Accel-Redirect"] = (
            f"/protected_blog_images{safe_filename}"
        )

        # Translation proxies must recognize derivatives as images, not HTML.
        response.headers["Content-Type"] = mimetype
    else:
        response = send_from_directory(
            "../data/blog_images",
            file_name,
            mimetype=mimetype,
            conditional=True,
        )
        response.headers["Accept-Ranges"] = "bytes"
    if re.fullmatch(r".+-responsive-v\d+-[a-f0-9]{16}-\d+w\.webp", file_name):
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable"
        )
    return response
