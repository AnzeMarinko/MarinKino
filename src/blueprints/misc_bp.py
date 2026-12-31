import csv
import json
import logging
import os
from copy import copy
from datetime import date, datetime
from math import isfinite
from urllib.parse import unquote, urlsplit

from flask import (
    Blueprint,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required

import newsletter
import site_access
from blog_content import load_posts
from blog_i18n import BLOG_LANGUAGES, messages, normalize_language
from blog_translation import translate_url
from blueprints.blog_bp import public_base_url
from utils import (
    get_guest_identity,
    is_current_admin_view,
    redis_client,
    safe_path,
)
from weather_service import (
    build_weather_data,
    fetch_ip_location,
    fetch_weather_for_location,
    geocode_location,
)

log = logging.getLogger(__name__)

misc_bp = Blueprint("misc", __name__)

GUEST_NEW_WORDS_HOURLY_LIMIT = 20

BLOG_DATA_FILE = os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "blog_posts.json"
)

# Global variables
users = {}
send_mail = None


def load_blog_posts():
    return load_posts(BLOG_DATA_FILE)


def init_misc_bp(_users, _send_mail=None):
    """Initialize blueprint with app context"""
    global users, send_mail
    users = _users
    send_mail = _send_mail


@misc_bp.route("/favicon.ico")
def favicon():
    return send_from_directory(
        "static", "blog_favicon_io/android-chrome-512x512.png"
    )


@misc_bp.route("/pod_krinko")
def pod_krinko():
    return render_template(
        "pod_krinko.html",
        pagetitle="Pod krinko",
    )


# Initialize pod_krinko
try:
    with open(
        "data/pod_krinko_besede.csv", encoding="utf-8-sig", newline=""
    ) as source:
        reader = csv.reader(source, delimiter=";")
        next(reader, None)  # The first row contains column labels.
        pod_krinko_words = [row for row in reader if row]
except FileNotFoundError:
    pod_krinko_words = [
        ["mačka", "pes"],
        ["morje", "jezero"],
        ["hruška", "jabolko"],
    ]


@misc_bp.route("/pod_krinko/new_words")
def pod_krinko_new_words():
    import random

    if not current_user.is_authenticated:
        identity = get_guest_identity()
        key = (
            f"pod_krinko:new_words:{identity}:"
            f"{datetime.now().strftime('%Y%m%d%H')}"
        )
        count = redis_client.incr(key)
        if count == 1:
            redis_client.expire(key, 3600)
        if count > GUEST_NEW_WORDS_HOURLY_LIMIT:
            return jsonify({"error": "limit_exceeded"}), 429

    new_words = copy(
        pod_krinko_words[random.randint(0, len(pod_krinko_words) - 1)]
    )
    random.shuffle(new_words)
    word_1, word_2 = new_words[0], new_words[1]
    return [word_1.strip().lower(), word_2.strip().lower()]


@misc_bp.route("/pod_krinko/limit")
def pod_krinko_limit():
    return render_template(
        "limit_exceeded.html",
        section="te igre",
        pagetitle="Dovolj te igre za danes",
    )


@misc_bp.route("/newsletter_image/file/<path:filename>")
def newsletter_image(filename):
    if os.path.splitext(filename)[1].lower() not in {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
    }:
        return "", 404
    try:
        _ = safe_path("data/newsletter_images", filename)
    except ValueError:
        return "", 404
    user = (
        current_user.id
        if current_user.is_authenticated
        else request.args.get("user", "guest")
    )
    if user in users:
        redis_client.incr(
            f"newsletter_views:{date.today().isoformat()[:7]}:{user}"
        )
    return send_from_directory(
        "../data/newsletter_images", filename, conditional=True
    )


@misc_bp.route("/admin/view_emails")
@login_required
def view_emails():
    if not is_current_admin_view(current_user):
        return redirect(url_for("home"))
    is_for_mail = request.args.get("is_for_mail", "false") == "true"
    template_name = request.args.get("template_name", "mail_newuser") + ".html"
    post = load_blog_posts().get("moja_srcna_izbranka")
    preview_context = {}
    if template_name == "mail_newuser.html":
        preview_context["invite"] = site_access.invitation(
            {"grants": {"additional": not site_access.enabled()}}
        )
    if template_name in {
        "mail_blog_post.html",
        "mail_blog_subscription_confirmation.html",
    }:
        language = normalize_language(request.args.get("lang"))
        base_url = public_base_url() or request.host_url.rstrip("/")
        post = post or {
            "id": "preview",
            "title": "Primer nove objave",
            "excerpt": "Primer povzetka objave za predogled e-pošte.",
        }
        preview_context = {
            "mail_copy": messages(language),
            "mail_language": language,
            "mail_direction": BLOG_LANGUAGES[language]["direction"],
            "mail_base_url": base_url,
            "domain": urlsplit(base_url).netloc,
            "blog_url": translate_url(
                base_url + url_for("blog.blog_list"), language
            ),
            "post_url": translate_url(
                base_url
                + url_for("blog.blog_post", post_id=post.get("id", "preview")),
                language,
            ),
            "confirmation_url": base_url
            + url_for(
                "blog.blog_confirm_subscription",
                token="preview",
                lang=language,
            ),
        }
    return render_template(
        template_name,
        is_for_mail=is_for_mail,
        username="gost",
        email="gost@gost.si",
        password="gostejsi123",
        expiry_minutes=1440 if template_name == "mail_newuser.html" else 30,
        reset_link="https://...",
        pagetitle="Naslov - MarinKino",
        post=post,
        **preview_context,
    )


def newsletter_message(version):
    origin = public_base_url()
    if not origin:
        abort(503)
    copy = newsletter.content(version, origin)
    html = render_template(
        "mail_newsletters/new_year_2027.html",
        **copy,
        mail_base_url=origin,
        is_for_mail=True,
        account_mail=True,
        invite={"brand": "Rodovnik" if copy["trees"] else "anzemarinko.si"},
    )
    return dict(
        subject=copy["subject"],
        text=copy["text"],
        html=html,
        rodovnik=copy["trees"],
        batch_id="mail_newsletter"
        if copy["kino"] or copy["trees"]
        else "site_news_2027",
    )


@misc_bp.route("/admin/send_emails", methods=["GET", "POST"])
@login_required
def send_admin_emails():
    if not is_current_admin_view(current_user):
        return redirect(url_for("home"))
    state = newsletter.rollout()
    recipients = [
        dict(
            name=name,
            emails=list(row["emails"]),
            edition=version,
            uid=row.get("site_id"),
        )
        for name, row in users.items()
        if row.get("emails") and (version := newsletter.edition(row, state))
    ]
    if request.method == "POST":
        data = request.get_json()
        if (
            not isinstance(data, dict)
            or data.get("campaign") != newsletter.CAMPAIGN
            or data.get("whole_list") not in ("true", "false")
        ):
            abort(400)
        test = data["whole_list"] == "false"
        if test:
            recipients = [
                r for r in recipients if r["name"] == current_user.id
            ]
            if not recipients or data.get("edition") not in tuple(
                newsletter.EDITIONS
            ):
                abort(400)
        elif "edition" in data:
            abort(400)
        messages = {}
        for recipient in recipients:
            version = data["edition"] if test else recipient["edition"]
            if version not in messages:
                messages[version] = newsletter_message(version)
            send_mail(
                **messages[version],
                to=recipient["emails"],
                newsletter_check=dict(
                    name=recipient["name"],
                    uid=recipient["uid"],
                    edition=recipient["edition"],
                    test=test,
                ),
            )
        return {
            "queued": len(recipients),
            "emails": [r["name"] for r in recipients],
            "time": datetime.now().isoformat(),
        }
    return render_template(
        "admin_mailing.html",
        pagetitle="Novoletne novičke · 2027",
        recipients=recipients,
        editions=newsletter.EDITIONS,
        campaign=newsletter.CAMPAIGN,
        can_test=any(r["name"] == current_user.id for r in recipients),
    )


@misc_bp.route("/last_mail_newsletter")
@login_required
def last_mail_newsletter():
    version = request.args.get("edition")
    if version is not None:
        if not is_current_admin_view(current_user):
            abort(403)
    else:
        version = newsletter.edition(
            users[current_user.id], newsletter.rollout()
        )
    if version not in newsletter.EDITIONS:
        abort(404)
    return newsletter_message(version)["html"]


@misc_bp.route("/suggestions", methods=["GET"])
@login_required
def suggestions():
    """Stran za splošne predloge in komentarje"""
    return render_template(
        "suggestions.html",
        pagetitle="Predlogi in komentarji",
    )


@misc_bp.route("/weather")
def weather():
    requested_location = request.args.get("location")
    latitude = request.args.get("lat", type=float)
    longitude = request.args.get("lon", type=float)
    query = (requested_location or "").strip()[:120]
    search_warning = ""
    weather_error = ""

    if not query and latitude is None and longitude is None:
        try:
            saved_locations = json.loads(
                unquote(
                    request.cookies.get("marinkino_weather_locations", "[]")
                )
            )
            last_location = saved_locations[0]
            if isinstance(last_location, dict):
                query = str(last_location.get("name") or "").strip()[:120]
                latitude = float(last_location["lat"])
                longitude = float(last_location["lon"])
        except (
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            json.JSONDecodeError,
        ):
            pass

    query = query or "Ljubljana"
    search_results = []
    valid_coordinates = (
        latitude is not None
        and longitude is not None
        and isfinite(latitude)
        and isfinite(longitude)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    )
    if not valid_coordinates:
        search_failed = False
        try:
            search_results = geocode_location(query)[:5]
        except Exception:
            search_failed = True

        if search_results:
            chosen = search_results[0]
            latitude = float(chosen["latitude"])
            longitude = float(chosen["longitude"])
            location_name = chosen.get("name") or query
        else:
            latitude, longitude = 46.0569, 14.5058
            location_name = "Ljubljana"
            search_warning = (
                "Iskanje krajev trenutno ni na voljo. "
                "Prikazana je napoved za Ljubljano."
                if search_failed
                else f"Kraja »{query}« ni bilo mogoče najti. "
                "Prikazana je napoved za Ljubljano. "
                "Poskusi z bližnjim večjim krajem."
            )
    else:
        location_name = query

    latitude, longitude = round(latitude, 2), round(longitude, 2)
    try:
        weather_data = fetch_weather_for_location(
            latitude, longitude, location_name
        )
    except Exception:
        log.warning("Weather forecast unavailable", exc_info=True)
        weather_data = build_weather_data({}, location_name)
        weather_data["latitude"] = latitude
        weather_data["longitude"] = longitude
        weather_error = (
            "Vremenski podatki trenutno niso dosegljivi. "
            "Poskusi osvežiti stran ali izbrati drug kraj."
        )

    return render_template(
        "weather.html",
        pagetitle="Vreme",
        weather_view=True,
        query=query,
        weather=weather_data,
        search_results=search_results,
        search_warning=search_warning,
        weather_error=weather_error,
    )


@misc_bp.route("/weather/current-location")
def weather_current_location():
    client_ip = request.remote_addr
    location = fetch_ip_location(client_ip)
    if location is None:
        return jsonify(
            {"message": "Lokacije po IP-naslovu ni mogoče določiti."}
        ), 503
    return jsonify(location)
