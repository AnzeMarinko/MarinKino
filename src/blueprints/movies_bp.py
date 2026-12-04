import difflib
import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import current_user, login_required

from background_jobs import QueueFull
from mail_jobs import queue_mail
from movie_catalog import FILMS_ROOT, check_folder
from movie_downloads import archive_payload, archive_response, ready_archive
from movie_media import movie_sources
from security_storage import atomic_write_json, serialized_json
from utils import (
    FLASK_ENV,
    is_current_admin_view,
    redis_client,
    safe_path,
    users,
)

log = logging.getLogger(__name__)

movies_bp = Blueprint("movies", __name__)

# Genre mapping
GENRES_MAPPING = {
    "Drama": "Drama",
    "Drама": "Drama",
    "Comedy": "Komedija",
    "Комеdija": "Komedija",
    "Romance": "Romantika",
    "Romanca": "Romantika",
    "Family": "Druzinski",
    "Adventure": "Pustolovscina",
    "Pustolovski": "Pustolovscina",
    "Action": "Akcija",
    "Fantasy": "Fantazijski",
    "Domisljijski": "Fantazijski",
    "Mystery": "Misterij",
    "Western": "Vestern",
    "Musical": "Glasbeni",
    "Music": "Glasbeni",
    "Documentary": "Dokumentarni",
    "Biography": "Biografija",
    "History": "Zgodovinski",
    "War": "Vojni",
}

known_genres = []
for g in GENRES_MAPPING.values():
    if g not in known_genres:
        known_genres.append(g)

MOVIES_PER_PAGE = 40

# Initialize films
all_films = {
    m.folder.replace(FILMS_ROOT, ""): {
        "cover": m.cover.replace(FILMS_ROOT, ""),
        "thumbnail": m.thumbnail.replace(FILMS_ROOT, ""),
        "title": m.title,
        "original_title": m.original_title,
        "year": f" ({m.year})" if m.year else "",
        "folder": m.folder.replace(FILMS_ROOT, ""),
        "group_folder": m.folder.replace(FILMS_ROOT, "").split(os.sep)[1],
        "description": m.plot,
        "players": m.players.replace(";", ","),
        "runtimes": m.runtimes,
        "runtimes_by_files": m.runtimes_by_files,
        "slosinh": " Sinhronizirano" if m.slosinh else "",
        "genres": [
            GENRES_MAPPING.get(
                g,
                g.replace("č", "c")
                .replace("š", "s")
                .replace("ž", "z")
                .replace(" ", ""),
            )
            for g in m.genres
        ],
        "video_files": m.video_files,
        "video_files_m3u8": m.video_files_m3u8,
        "subtitles": m.subtitles,
        "subtitle_buttons": [
            subtitle.replace(".vtt", "")
            .lower()
            .replace("subs", "")
            .replace("subtitles-", "")
            .replace("_", "")
            .replace("si", "slo")
            .title()
            .replace("-Auto", " - Avtomatski prevod")
            for subtitle in m.subtitles
        ],
        "movie_id": f"mov_{i}",
        "recommendation_level": m.recommendation_level,
        "user_notes": m.user_notes,
        "ratings": m.ratings,
    }
    for i, m in enumerate(check_folder(FILMS_ROOT))
}

groups = [f["group_folder"] for f in all_films.values()]
group_folders = {
    g: g[3:].replace("-", " ").replace("series", "(Serija)").title().strip()
    + f" ({groups.count(g)})"
    for g in sorted(list(set(groups)))
}
recommendation_levels = ["", "recommend", "warm-recommend"]

global_movie_index = {}
for m in all_films.values():
    global_movie_index[m["movie_id"]] = m


def get_user_progress_data(user_id):
    data = redis_client.hgetall(f"prog:{user_id}")
    return {k: json.loads(v) for k, v in data.items()}


def add_watch_info(movie, user_data):
    movie = dict(movie)
    movie["watch_info"] = {}
    total_play_time = 0
    total_duration = 0
    sources = movie_sources(movie)
    for source in sources:
        video_file = source["id"]
        file_path = (
            os.path.join(movie["folder"][1:], video_file)
            .replace(".mp4", "")
            .replace("_Slo", "")
            .replace("_Eng", "")
        )
        watch_inf = user_data.get(file_path, {})
        last_play_time = watch_inf.get("last_play_time", 0)
        duration = watch_inf.get(
            "duration",
            float(
                movie["runtimes_by_files"].get(
                    video_file.replace(".mp4", "")
                    .replace("_Slo", "")
                    .replace("_Eng", ""),
                    movie["runtimes_by_files"].get(source["title"], 0),
                )
            )
            * 60,
        )
        watch_ratio = (
            round(last_play_time / duration * 100) if duration > 0 else 0
        )
        if duration > 0 and (
            watch_ratio > 90 or abs(duration - last_play_time) < 30
        ):
            watch_ratio = 100
            last_play_time = 0
        total_play_time += watch_ratio * duration / 100
        total_duration += duration
        movie["watch_info"][video_file] = {
            "last_play_time": last_play_time,
            "watch_ratio": watch_ratio,
        }
    movie["last_play_time"] = (
        movie["watch_info"][sources[0]["id"]]["last_play_time"]
        if sources
        else 0
    )
    movie["watch_ratio"] = (
        int(total_play_time / total_duration * 100)
        if total_duration > 0
        else 0
    )
    return movie


# Helper functions
def str_to_int(s):
    s = str(s)
    if len(s) == 0:
        return 0
    s = [int(i) for i in str(s.split(" ")[-1]).split("-")]
    return sum(s) / len(s)


def fuzzy_match(query, title):
    return difflib.SequenceMatcher(None, query, title.lower()).ratio()


def get_movies_statistics():
    """Calculate statistics for the home page"""
    stats = {
        "movies_count": 0,
        "movies_duration": 0.0,
        "cartoons_count": 0,
        "cartoons_duration": 0.0,
    }

    for film in all_films.values():
        try:
            runtimes_by_files = film.get("runtimes_by_files", {})
            runtime = sum(float(r) for r in runtimes_by_files.values())
            if "01-zbirke-risank" in film["group_folder"].lower():
                stats["cartoons_count"] += 1
                stats["cartoons_duration"] += runtime / 60
            else:
                stats["movies_count"] += 1
                stats["movies_duration"] += runtime / 60
        except Exception:
            pass

    return stats


# Main routes
@movies_bp.route("/movies")
def index():
    if (
        current_user.is_authenticated
        and session.get("view_as", None) != "anonymous"
    ):
        user_key = f"user_settings:{current_user.id}"
        movies_settings = redis_client.hget(user_key, "movies")
        movies_settings = (
            json.loads(movies_settings) if movies_settings else {}
        )

        new_settings = {}
        genre_filter = request.args.get(
            "genre", movies_settings.get("genre", "")
        )
        sort = request.args.get("sort", movies_settings.get("sort", ""))
        onlyunwatched = request.args.get(
            "onlyunwatched", movies_settings.get("onlyunwatched", "off")
        )
        onlyrecommended = request.args.get(
            "onlyrecommended", movies_settings.get("onlyrecommended", "off")
        )
        movietype = request.args.get(
            "movietype", movies_settings.get("movietype", "")
        )
        new_settings["genre"] = genre_filter
        new_settings["sort"] = sort
        new_settings["movietype"] = movietype
        new_settings["onlyunwatched"] = onlyunwatched
        new_settings["onlyrecommended"] = onlyrecommended
        redis_client.hset(user_key, "movies", json.dumps(new_settings))

        search_query = request.args.get("q", "").strip().lower()

        user_data = get_user_progress_data(current_user.id)
        movies = [
            m
            for m in all_films.values()
            if (m["group_folder"] == movietype)
            or (movietype == "")
            or search_query
        ]

        if search_query:
            scored = []

            for m in movies:
                title = m["title"].lower()
                original_title = (
                    m["original_title"].lower() if m["original_title"] else ""
                )
                description = (
                    m["description"].lower() if m["description"] else ""
                )
                players = m["players"].lower() if m["players"] else ""
                score = max(
                    fuzzy_match(search_query, title),
                    fuzzy_match(search_query, original_title),
                    fuzzy_match(search_query, players) * 0.8,
                    fuzzy_match(search_query, description) * 0.5,
                )

                if (
                    search_query in title
                    or search_query in original_title
                    or search_query in players
                    or search_query in description
                ):
                    score += 0.3

                if score > 0.4:
                    m["_score"] = score
                    scored.append(m)

            movies = sorted(scored, key=lambda x: x["_score"], reverse=True)
        else:
            if genre_filter:
                movies = [
                    m for m in movies if genre_filter in m.get("genres", [])
                ]
            if onlyrecommended == "on":
                movies = [m for m in movies if m["recommendation_level"]]

            if sort:
                movies = sorted(
                    movies,
                    key=lambda m: (
                        str_to_int(m["runtimes"])
                        if "runtime" in sort
                        else m["title"]
                    ),
                    reverse="desc" in sort,
                )
            else:
                random.shuffle(movies)

        movies = [add_watch_info(m, user_data) for m in movies]
        if not search_query and onlyunwatched == "on":
            movies = [m for m in movies if m["watch_ratio"] < 100]

        movie_ids = [m["movie_id"] for m in movies]
        cache_key = f"cache:movies:{current_user.id}"
        redis_client.delete(cache_key)
        if movie_ids:
            redis_client.rpush(cache_key, *movie_ids)
            redis_client.expire(cache_key, 3600)
    else:
        if current_user.is_authenticated:
            cache_key = f"cache:movies:{current_user.id}"
            redis_client.delete(cache_key)
        genre_filter = request.args.get("genre")
        sort = request.args.get("sort")
        onlyunwatched = request.args.get("onlyunwatched")
        onlyrecommended = request.args.get("onlyrecommended")
        movietype = request.args.get("movietype")
        movies = []

    movies_page = movies[:MOVIES_PER_PAGE]
    has_more = len(movies) > MOVIES_PER_PAGE

    return render_template(
        "movies.html",
        pagetitle="MarinKino",
        movies=[public_movie(movie) for movie in movies_page],
        has_more=has_more,
        page=1,
        selected_movietype=movietype,
        selected_genre=genre_filter,
        sort=sort,
        onlyunwatched=onlyunwatched == "on",
        onlyrecommended=onlyrecommended == "on",
        group_folders={
            k: v
            for k, v in group_folders.items()
            if (
                is_current_admin_view(current_user)
                or "neurejen" not in k.lower()
            )
        },
        known_genres=known_genres,
    )


def public_movie(movie):
    fields = {
        "cover",
        "thumbnail",
        "title",
        "original_title",
        "year",
        "folder",
        "group_folder",
        "description",
        "players",
        "runtimes",
        "slosinh",
        "genres",
        "movie_id",
        "recommendation_level",
        "watch_ratio",
        "watch_info",
        "last_play_time",
        "ratings_summary",
    }
    result = {key: value for key, value in movie.items() if key in fields}
    result["is_admin"] = is_current_admin_view(current_user)
    return result


@movies_bp.route("/movies/page")
@login_required
def movies_page():
    try:
        page = max(0, min(int(request.args.get("page", 1)), 10000))
    except ValueError:
        abort(400)

    cache_key = f"cache:movies:{current_user.id}"
    start = page * MOVIES_PER_PAGE
    end = start + MOVIES_PER_PAGE - 1

    page_ids = redis_client.lrange(cache_key, start, end)
    movies_page = [
        global_movie_index[mid]
        for mid in page_ids
        if mid in global_movie_index
    ]

    has_more = end < redis_client.llen(cache_key) - 1

    return {
        "movies": [
            public_movie(
                add_watch_info(m, get_user_progress_data(current_user.id))
            )
            for m in movies_page
        ],
        "has_more": has_more,
    }


@movies_bp.route("/movies/play/<movies_subfolder>/<movie_folder>")
@login_required
def play_movie(movies_subfolder, movie_folder):
    user_data = get_user_progress_data(current_user.id)

    film_candidate = all_films.get(
        os.path.sep + os.path.join("", movies_subfolder, movie_folder)
    )
    if film_candidate is None:
        log.error("There is no film candidates!")
        return "", 404

    film = add_watch_info(film_candidate, user_data)
    sources = movie_sources(film)
    subtitles = film["subtitles"]
    subtitle_buttons = film["subtitle_buttons"]
    ratings = film["ratings"]

    if sources:
        slosubs_file = None
        for subs in subtitles:
            if "slo" in subs.lower() or "si" in subs.lower():
                slosubs_file = subs
        film["ratings_summary"] = _compute_ratings_summary(ratings)

        is_collection = len(sources) > 1
        first = sources[0]
        video_file_m3u8 = (
            first["path"] if first["is_hls"] and not is_collection else None
        )
        for source in sources:
            source["url"] = url_for(
                ".movie_file",
                filename=(
                    f"{movies_subfolder}/{movie_folder}/{source['path']}"
                ),
            )
            source["progress_url"] = url_for(
                ".movie_file",
                filename=f"{movies_subfolder}/{movie_folder}/{source['id']}",
            )

        return render_template(
            "player.html",
            pagetitle=film["title"] + film["year"],
            is_collection=is_collection,
            movie=film,
            known_genres=known_genres,
            group_folder=movies_subfolder,
            folder=movie_folder,
            video_file=first["id"],
            video_file_m3u8=video_file_m3u8,
            video_files=[source["id"] for source in sources],
            video_sources=sources,
            progress_source_url=first["progress_url"],
            subtitles=subtitles,
            slosubs_file=slosubs_file,
            subtitle_buttons=subtitle_buttons,
        )
    else:
        log.error("No video files!")
        return "", 404


def _download_film(group, folder):
    film = all_films.get("/" + group + "/" + folder)
    if (
        film is None
        or not Path(safe_path(FILMS_ROOT, f"{group}/{folder}")).is_dir()
    ):
        abort(404)
    return film


def _archive_job_key(group, folder):
    identity = json.dumps([current_user.get_id(), group, folder])
    return "archive:" + hashlib.sha256(identity.encode()).hexdigest()


def _download_job(group, folder, job_id):
    job = current_app.extensions["jobs"].get(job_id)
    if (
        job is None
        or job["kind"] != "archive"
        or job["owner"] != current_user.get_id()
        or job["dedupe_key"] != _archive_job_key(group, folder)
    ):
        abort(404)
    return job


@movies_bp.get("/movies/download/<movies_subfolder>/<movie_folder>")
@login_required
def download_movie(movies_subfolder, movie_folder):
    film = _download_film(movies_subfolder, movie_folder)
    response = archive_response(
        film,
        FILMS_ROOT,
        movies_subfolder,
        movie_folder,
        FLASK_ENV == "production",
    )
    if response is not None:
        return response
    job_id = request.args.get("job")
    job = (
        _download_job(movies_subfolder, movie_folder, job_id)
        if job_id
        else None
    )
    return render_template(
        "movie_download.html",
        pagetitle="Prenos filma",
        movie=film,
        job_state=job["state"] if job else None,
        status_url=url_for(
            "movies.download_status",
            movies_subfolder=movies_subfolder,
            movie_folder=movie_folder,
            job_id=job_id,
        )
        if job
        else "",
        prepare_url=url_for(
            "movies.prepare_download",
            movies_subfolder=movies_subfolder,
            movie_folder=movie_folder,
        ),
    )


@movies_bp.post("/movies/download/<movies_subfolder>/<movie_folder>/prepare")
@login_required
def prepare_download(movies_subfolder, movie_folder):
    film = _download_film(movies_subfolder, movie_folder)
    download_url = url_for(
        "movies.download_movie",
        movies_subfolder=movies_subfolder,
        movie_folder=movie_folder,
    )
    if ready_archive(FILMS_ROOT, movies_subfolder, movie_folder) is not None:
        if request.accept_mimetypes.best == "text/html":
            return redirect(download_url, code=303)
        return jsonify(state="done", download_url=download_url)
    try:
        job = current_app.extensions["jobs"].enqueue(
            "archive",
            archive_payload(
                film,
                FILMS_ROOT,
                movies_subfolder,
                movie_folder,
            ),
            owner=current_user.get_id(),
            dedupe_key=_archive_job_key(movies_subfolder, movie_folder),
        )
    except QueueFull:
        return jsonify(
            error="Vrsta za pripravo je polna. Poskusi pozneje."
        ), 503
    if request.accept_mimetypes.best == "text/html":
        return redirect(
            url_for(
                "movies.download_movie",
                movies_subfolder=movies_subfolder,
                movie_folder=movie_folder,
                job=job["id"],
            ),
            code=303,
        )
    return jsonify(
        state=job["state"],
        page_url=url_for(
            "movies.download_movie",
            movies_subfolder=movies_subfolder,
            movie_folder=movie_folder,
            job=job["id"],
        ),
        status_url=url_for(
            "movies.download_status",
            movies_subfolder=movies_subfolder,
            movie_folder=movie_folder,
            job_id=job["id"],
        ),
    ), 202


@movies_bp.get(
    "/movies/download/<movies_subfolder>/<movie_folder>/status/<job_id>"
)
@login_required
def download_status(movies_subfolder, movie_folder, job_id):
    _download_film(movies_subfolder, movie_folder)
    job = _download_job(movies_subfolder, movie_folder, job_id)
    state = job["state"]
    if state == "done":
        if ready_archive(FILMS_ROOT, movies_subfolder, movie_folder) is None:
            return jsonify(
                state="failed", error="Arhiv je potekel. Začni znova."
            )
        return jsonify(
            state=state,
            download_url=url_for(
                "movies.download_movie",
                movies_subfolder=movies_subfolder,
                movie_folder=movie_folder,
            ),
        )
    return jsonify(state=state)


def _compute_ratings_summary(ratings):
    # ratings may be lists of raw values or dicts like {"user": id, "value": v}
    def extract(vals):
        out = []
        for v in vals or []:
            if isinstance(v, dict):
                out.append(v.get("value"))
            else:
                out.append(v)
        return out

    def summary(key):
        vals = [x for x in extract(ratings.get(key, [])) if x is not None]
        try:
            nums = [float(x) for x in vals]
        except Exception:
            nums = []
        if not nums:
            return {"count": 0, "avg": None}
        return {
            "count": len(nums),
            "avg": round(sum(nums) / len(nums), 1 if "age" not in key else 0),
        }

    return {
        "would_watch_again": summary("would_watch_again"),
        "violence": summary("violence"),
        "sexual": summary("sexual"),
        "age_group": summary("age_group"),
        "video_quality": summary("video_quality"),
        "subtitles_quality": summary("subtitles_quality"),
    }


@movies_bp.route("/movies/rate", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def rate_movie():
    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        if not movie_folder or movie_folder not in all_films:
            return {"status": "error", "message": "Film ne obstaja"}, 404

        violence = int(data.get("violence", 0))
        sexual = int(data.get("sexual", 0))
        age_group = int(data.get("age_group", 0))
        would_watch = int(data.get("would_watch_again", 0))
        video_quality = int(data.get("video_quality", 0))
        subtitles_quality = int(data.get("subtitles_quality", 0))

        metadata_file = os.path.join(
            FILMS_ROOT, movie_folder[1:], "readme.json"
        )
        with open(metadata_file, "r", encoding="utf-8") as f:
            movie_metadata = json.loads(f.read())

        if "ratings" not in movie_metadata:
            movie_metadata["ratings"] = {
                "violence": [],
                "sexual": [],
                "age_group": [],
                "would_watch_again": [],
                "video_quality": [],
                "subtitles_quality": [],
            }

        user_id = getattr(current_user, "id", None) or str(current_user)

        def upsert(key, value):
            lst = movie_metadata["ratings"].setdefault(key, [])
            # find existing entry by user
            for item in lst:
                if item.get("user") == user_id:
                    item["value"] = value
                    return
            # otherwise append
            lst.append({"user": user_id, "value": value})

        # store when provided
        if 1 <= violence <= 5:
            upsert("violence", int(violence))
        if 1 <= sexual <= 5:
            upsert("sexual", int(sexual))
        if 1 <= would_watch <= 5:
            upsert("would_watch_again", int(would_watch))
        if 1 <= video_quality <= 5:
            upsert("video_quality", int(video_quality))
        if 1 <= subtitles_quality <= 5:
            upsert("subtitles_quality", int(subtitles_quality))
        try:
            # age_group might be years (any positive int)
            if age_group and int(age_group) > 0:
                upsert("age_group", int(age_group))
        except Exception:
            pass

        atomic_write_json(metadata_file, movie_metadata)

        # update in-memory
        all_films[movie_folder]["ratings"] = movie_metadata.get("ratings", {})

        summary = _compute_ratings_summary(movie_metadata.get("ratings", {}))
        log.info(
            f"New ratings added to {movie_folder}. New ratings: {summary}"
        )

        # Pošlji obvestilo administratorju o novih ocenah
        try:
            movie_title = all_films[movie_folder].get("title", movie_folder)
            admin_email = users.get("admin", {}).get(
                "emails", [os.getenv("GMAIL_USERNAME")]
            )[0]

            rating_fields = [("Film", movie_title), ("Uporabnik", user_id)]
            for label, value in [
                ("Nasilje", violence),
                ("Spolnost", sexual),
                ("Priporočilo", would_watch),
                ("Kvaliteta videa", video_quality),
                ("Kvaliteta podnapisov", subtitles_quality),
            ]:
                if value:
                    rating_fields.append((label, f"{value}/5"))
            if age_group:
                rating_fields.append(("Primerna starost", f"+{age_group}"))
            email_html = render_template(
                "mail_notification.html",
                notification_title="Nove ocene filma",
                notification_fields=rating_fields,
                notification_action_url=(
                    f"https://{os.getenv('WWW_DOMAIN') or request.host}"
                    f"/movies/play{movie_folder}"
                ),
                notification_action_label="Pojdi na film",
            )

            queue_mail(
                to=[admin_email],
                subject=f"Nove ocene za film: {movie_title}",
                html=email_html,
            )
            log.info(
                "Obvestilo o novih ocenah poslan"
                f" administratorju za film {movie_folder}"
            )
        except Exception as e:
            log.error(f"Napaka pri pošiljanju obvestila o ocenah: {e}")

        return {"status": "success"}, 200

    except Exception as e:
        log.error(f"Napaka pri shranjevanju ocene: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi ocene"}, 500


@movies_bp.route(
    "/movies/remove/<movies_subfolder>/<movie_folder>", methods=["POST"]
)
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def remove_movie(movies_subfolder, movie_folder):
    global all_films
    if not is_current_admin_view(current_user):
        return redirect(url_for("home"))
    removing_folder = os.path.sep + os.path.join(
        "", movies_subfolder, movie_folder
    )
    if removing_folder not in all_films.keys():
        log.error(f"Manjka film za odstranjevanje: {removing_folder}")
        return {"status": "missing", "folder": removing_folder}
    all_films.pop(removing_folder)
    removing_folder = os.path.join(FILMS_ROOT, movies_subfolder, movie_folder)
    for filename in os.listdir(removing_folder):
        try:
            path = safe_path(
                FILMS_ROOT,
                os.path.join(movies_subfolder, movie_folder, filename),
            )
        except ValueError:
            return "", 404
        try:
            if os.path.isfile(path) or os.path.islink(path):
                os.remove(path)
            elif os.path.isdir(path):
                shutil.rmtree(path)
        except Exception as e:
            log.error(f"Napaka pri brisanju {path}: {e}")
    shutil.rmtree(removing_folder)
    log.info(f"Film {removing_folder} odstranjen")
    return {"status": "success", "folder": removing_folder}


@movies_bp.route("/movies/recommend", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def remcommend_movie():
    global all_films
    if not is_current_admin_view(current_user):
        return redirect(url_for("home"))
    data = json.loads(request.data)

    recommendation_level = data["recommendation_level"]
    recommending_folder = data["movieFolder"]
    if recommending_folder not in all_films.keys():
        log.error(f"Manjka film za predlog: {recommending_folder}")
        return {"status": "missing", "folder": recommending_folder}

    if recommendation_level not in recommendation_levels:
        log.error(f"Neveljaven nivo priporočila: {recommendation_level}")
        return {
            "status": "invalid_level",
            "recommendation_level": recommendation_level,
        }

    all_films[recommending_folder]["recommendation_level"] = (
        recommendation_level
    )
    recommending_metadata_file = os.path.join(
        FILMS_ROOT, recommending_folder[1:], "readme.json"
    )
    with open(recommending_metadata_file, "r", encoding="utf-8") as f:
        movie_metadata = json.loads(f.read())
    movie_metadata["recommendation_level"] = recommendation_level
    atomic_write_json(recommending_metadata_file, movie_metadata)
    log.info(
        f"Filmu {recommending_folder} nastavljen nivo priporočila:"
        f" '{recommendation_level}'"
    )
    return {
        "status": "success",
        "folder": recommending_folder,
        "recommendation_level": recommendation_level,
    }


@movies_bp.route("/movies/file/<path:filename>")
@login_required
def movie_file(filename):
    if Path(filename).suffix.lower() not in {
        ".mp4",
        ".mkv",
        ".avi",
        ".vob",
        ".webm",
        ".m3u8",
        ".m4s",
        ".ts",
        ".aac",
        ".vtt",
        ".srt",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
    }:
        abort(404)
    try:
        # Preverimo varnost poti (da ne more nihče z ../ uiti iz mape s filmi)
        _ = safe_path(
            FILMS_ROOT,
            filename,
        )
        if not os.path.exists(os.path.join(FILMS_ROOT, filename)):
            abort(404)
    except ValueError:
        abort(404)

    if FLASK_ENV == "production":
        # Nginx X-Accel-Redirect (Produkcija)
        response = make_response()
        safe_uri_path = quote(filename)
        if not safe_uri_path.startswith("/"):
            safe_uri_path = "/" + safe_uri_path

        response.headers["X-Accel-Redirect"] = (
            f"/protected_movies{safe_uri_path}"
        )

        # Nginx bo sam določil MIME tip na podlagi končnic (.m3u8, .mp4, .vtt)
        response.headers["Content-Type"] = ""
    else:
        # Lokalni razvoj (Flask)
        mimetype = None
        if filename.endswith(".m3u8"):
            mimetype = "application/vnd.apple.mpegurl"
        elif filename.endswith(".mp4") or filename.endswith(".ts"):
            mimetype = "video/mp4"
        elif filename.endswith(".vtt"):
            mimetype = "text/vtt"
        elif filename.endswith(".srt"):
            mimetype = "application/x-subrip"

        # send_from_directory zdaj sprejme celotno pot
        # 'filename' neposredno iz korena
        response = send_from_directory(
            "../data/movies",
            filename,
            conditional=True,
            mimetype=mimetype,
        )
        response.headers["Accept-Ranges"] = "bytes"
        if filename.endswith(".mp4") or filename.endswith(".ts"):
            response.direct_passthrough = True

    # =========================================================
    # METRIKA IN REDIS (Samo za video datoteke)
    # =========================================================
    if filename.endswith(".mp4") or filename.endswith(".ts"):
        if FLASK_ENV != "production":
            response.headers["Content-Type"] = "video/mp4"

        # Beleženje začetka ogleda v Redis
        range_header = request.headers.get("Range")
        if (
            range_header
            and "audio.ts" not in filename
            and "audio2.ts" not in filename
        ):
            match = re.match(r"bytes=(\d+)-(\d+)?", range_header)
            if match:
                start = int(match.group(1))
                if start == 0:
                    try:
                        aux_filename = _progress_key(
                            str(Path(filename).parent)
                            if filename.endswith(".ts")
                            else filename
                        )
                        user_key = f"prog:{current_user.id}"
                        data = redis_client.hget(user_key, aux_filename)
                        data = json.loads(data) if data else {}
                        data["last_start_time"] = datetime.now().isoformat()[
                            :16
                        ]
                        data["count_start_time"] = (
                            data.get("count_start_time", 0) + 1
                        )
                        redis_client.hset(
                            user_key, aux_filename, json.dumps(data)
                        )
                    except Exception as e:
                        print(f"Redis error: {e}")
                        pass

    # Slikice (platnice)
    elif "cover_thumb.jpg" in filename:
        response.headers["Content-Type"] = "image/jpeg"
        response.headers["Cache-Control"] = "public, max-age=2592000"  # 30 dni

    # Podnapisi (Lokalni razvoj)
    elif filename.endswith(".vtt") and FLASK_ENV != "production":
        response.headers["Content-Type"] = "text/vtt"
    elif filename.endswith(".srt") and FLASK_ENV != "production":
        response.headers["Content-Type"] = "application/x-subrip"

    return response


def _progress_key(filename):
    return (
        unquote(filename.split("/movies/file/")[-1])
        .removesuffix("/master.m3u8")
        .replace(".mp4", "")
        .replace("_Slo", "")
        .replace("_Eng", "")
    )


def _valid_progress_keys():
    return {
        _progress_key(os.path.join(film["folder"].lstrip("/"), source["id"]))
        for film in all_films.values()
        for source in movie_sources(film)
    }


@movies_bp.route("/movies/video-progress", methods=["POST"])
@login_required
def video_progress():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("filename"), str):
        abort(400)
    filename = _progress_key(data["filename"])
    if filename not in _valid_progress_keys():
        abort(404)
    try:
        position, duration = (
            float(data["currentTime"]),
            float(data["duration"]),
        )
        if not all(math.isfinite(value) for value in (position, duration)):
            raise ValueError
        if not 0 < duration <= 172800 or not 0 <= position <= duration + 1:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        abort(400)
    current_time = int(position)
    duration = round(duration, 1)

    user_key = f"prog:{current_user.id}"

    user_data = redis_client.hget(user_key, filename)
    user_data = json.loads(user_data) if user_data else {}

    last_play_time = user_data.get("last_play_time", 0)
    total_play_time = user_data.get("total_play_time", 0)

    from_last = current_time - last_play_time
    if 0 < from_last < 60:
        total_play_time += from_last

    user_data["duration"] = duration
    user_data["last_play_time"] = current_time
    user_data["total_play_time"] = total_play_time

    redis_client.hset(user_key, filename, json.dumps(user_data))

    return "", 204


@movies_bp.route("/movies/progress-change", methods=["POST"])
@login_required
def video_progress_change():
    data = json.loads(request.data)
    selected_movie = None
    for f in all_films.values():
        if f["movie_id"] == data["movieId"]:
            selected_movie = f
            break
    if selected_movie is None:
        return "", 204

    user_key = f"prog:{current_user.id}"

    for source in movie_sources(selected_movie):
        filename = _progress_key(
            os.path.join(selected_movie["folder"].lstrip("/"), source["id"])
        )
        user_data = redis_client.hget(user_key, filename)
        user_data = json.loads(user_data) if user_data else {}

        if "duration" not in user_data.keys():
            duration = (
                float(
                    selected_movie["runtimes_by_files"].get(
                        source["id"].removesuffix(".mp4"),
                        selected_movie["runtimes_by_files"].get(
                            source["title"], 0
                        ),
                    )
                )
                * 60
            )
            user_data["duration"] = duration
        else:
            duration = user_data["duration"]

        user_data["last_play_time"] = (
            0 if int(data["izbor"]) == 0 else duration
        )
        redis_client.hset(user_key, filename, json.dumps(user_data))

    return "", 204


@movies_bp.route("/movies/add-comment", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def add_comment():
    """Dodaj komentar na film"""
    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        author_name = current_user.id
        author_email = current_user.emails[0]
        comment_text = data.get("comment", "").strip()
        comment_type = data.get("comment_type", "komentar").strip()

        # Validacija
        if not movie_folder or (
            movie_folder not in all_films and movie_folder != "Splošno"
        ):
            log.error(f"Neveljaven film za komentar: {movie_folder}")
            return {"status": "error", "message": "Film ne obstaja"}, 404

        if len(comment_text) > 4000 or len(comment_type) > 80:
            return {"status": "error", "message": "Komentar je predolg"}, 400
        if not comment_text or len(comment_text) < 5:
            msg = "Komentar mora biti dolg vsaj 5 znakov"
            return {"status": "error", "message": msg}, 400

        # Priprava komentarja
        random_index = str(random.randint(1, 1000000))
        comment_obj = {
            "author": author_name,
            "email": author_email,
            "text": comment_text,
            "comment_type": comment_type,
            "date": datetime.now(timezone.utc).isoformat(),
            "type": "ideja",
            "admin_response": None,
            "random_index": random_index,
        }

        # Branje metapodatkov filma
        is_splosno = movie_folder == "Splošno"
        if is_splosno:
            metadata_file = os.path.join(FILMS_ROOT, "users_comments.json")
        else:
            metadata_file = os.path.join(
                FILMS_ROOT, movie_folder[1:], "readme.json"
            )

        if not os.path.exists(metadata_file):
            if is_splosno:
                movie_metadata = {}
            else:
                log.error(f"Manjka metadata datoteka: {metadata_file}")
                return {
                    "status": "error",
                    "message": "Napaka pri obdelavi",
                }, 500
        else:
            with open(metadata_file, "r", encoding="utf-8") as f:
                movie_metadata = json.loads(f.read())

        # Inicializacija user_notes če ne obstajajo
        if "user_notes" not in movie_metadata:
            movie_metadata["user_notes"] = {}

        # Dodaj komentar
        movie_metadata["user_notes"][random_index] = comment_obj

        # Shranjuj metapodatke
        atomic_write_json(metadata_file, movie_metadata)

        # Posodobi in-memory podatke
        if not is_splosno:
            all_films[movie_folder]["user_notes"] = movie_metadata[
                "user_notes"
            ]
            movie_title = all_films[movie_folder]["title"]
        else:
            movie_title = "Splošno"

        admin_email = users.get("admin", {}).get(
            "emails", [os.getenv("GMAIL_USERNAME")]
        )[0]

        email_html = render_template(
            "mail_notification.html",
            notification_title=f"Nov {comment_type}",
            notification_fields=[
                ("Film", movie_title),
                ("Avtor", author_name),
                ("E-pošta", author_email),
            ],
            notification_sections=[("Komentar", comment_text)],
            notification_action_url=(
                f"https://{os.getenv('WWW_DOMAIN') or request.host}/admin"
            ),
            notification_action_label="Odpri administracijo",
        )

        try:
            queue_mail(
                to=[admin_email],
                subject=f"Nov {comment_type}: {movie_title}",
                html=email_html,
            )
            log.info(
                "Mail s komentarjem poslan administratorju"
                f" za film {movie_folder}"
            )
        except Exception as e:
            log.error(f"Napaka pri pošiljanju maila: {e}")

        log.info(f"Nov {comment_type} dodan {movie_folder} od {author_name}")
        return {"status": "success", "message": "Hvala za vaš komentar!"}, 200

    except Exception as e:
        log.error(f"Napaka pri dodajanju komentarja: {e}")
        return {
            "status": "error",
            "message": "Napaka pri obdelavi komentarja",
        }, 500


# Tip opozoril s privzetimi ikonami
ALERT_TYPES = {
    "opozorilo": "bi-exclamation-diamond-fill",
    "ideja": "bi-lightbulb-fill",
}


@movies_bp.route("/movies/admin-comment", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def admin_comment():
    """Dodaj admin odgovor na komentar"""
    if not is_current_admin_view(current_user):
        return {"status": "error", "message": "Dostop ni dovoljen"}, 403

    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        comment_index = data.get("commentIndex")
        admin_response = data.get("response", "").strip()

        # Validacija
        if not movie_folder or (
            movie_folder not in all_films.keys() and movie_folder != "Splošno"
        ):
            log.error(f"Neveljaven film: {movie_folder}")
            return {"status": "error", "message": "Film ne obstaja"}, 404

        if len(admin_response) > 4000:
            return {"status": "error", "message": "Odgovor je predolg"}, 400
        if admin_response is None or len(admin_response) == 0:
            return {
                "status": "error",
                "message": "Odgovor ne sme biti prazen",
            }, 400

        # Branje metapodatkov
        is_splosno = movie_folder == "Splošno"
        if is_splosno:
            metadata_file = os.path.join(FILMS_ROOT, "users_comments.json")
        else:
            metadata_file = os.path.join(
                FILMS_ROOT, movie_folder[1:], "readme.json"
            )

        with open(metadata_file, "r", encoding="utf-8") as f:
            movie_metadata = json.loads(f.read())

        if (
            "user_notes" not in movie_metadata
            or comment_index not in movie_metadata["user_notes"].keys()
        ):
            return {"status": "error", "message": "Komentar ne obstaja"}, 404

        # Dodaj admin odgovor
        movie_metadata["user_notes"][comment_index]["admin_response"] = (
            admin_response
        )
        movie_metadata["user_notes"][comment_index]["admin_response_date"] = (
            datetime.now(timezone.utc).isoformat()
        )

        # Shranjuj
        atomic_write_json(metadata_file, movie_metadata)

        # Posodobi in-memory podatke
        if not is_splosno:
            all_films[movie_folder]["user_notes"] = movie_metadata[
                "user_notes"
            ]
            movie_title = all_films[movie_folder]["title"]
        else:
            movie_title = "Splošno"

        user_email = movie_metadata["user_notes"][comment_index]["email"]

        email_html = render_template(
            "mail_notification.html",
            notification_title="Odgovor na vaš komentar",
            notification_fields=[("Film", movie_title)],
            notification_sections=[
                (
                    "Vaš komentar",
                    movie_metadata["user_notes"][comment_index]["text"],
                ),
                ("Odgovor", admin_response),
            ],
        )

        try:
            queue_mail(
                to=[user_email],
                subject=f"Odgovor na vaš komentar: {movie_title}",
                html=email_html,
            )
            log.info(f"Odgovor poslan avtorju komentarja na {user_email}")
        except Exception as e:
            log.error(f"Napaka pri pošiljanju maila avtorju: {e}")

        log.info(f"Admin odgovor dodan na komentar filma {movie_folder}")

        # Pripravi seznam obstoječih opozoril za odgovor
        alerts = [
            {
                "index": i,
                "icon": ALERT_TYPES.get(note.get("type", "ideja")),
                "type": note.get("type", "ideja"),
                "text": note.get("text"),
                "author": note.get("author"),
                "date": note.get("date")[:16],
                "is_admin": note.get("is_admin", False),
            }
            for i, note in movie_metadata["user_notes"].items()
            if note.get("is_admin", False)
        ]

        return {
            "status": "success",
            "message": "Odgovor je bil poslan",
            "movie_folder": movie_folder,
            "movie_title": movie_title,
            "current_alerts": alerts,
        }, 200

    except Exception as e:
        log.error(f"Napaka pri dodajanju admin odgovora: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi"}, 500


@movies_bp.route("/movies/get-comments", methods=["GET"])
@login_required
def get_comments():
    """Pridobi vse uporabniške komentarje za admin panel (ne admin opozoril)"""
    if not is_current_admin_view(current_user):
        return {"status": "error", "message": "Dostop ni dovoljen"}, 403

    try:
        comments_list = []

        metadata_file = os.path.join(FILMS_ROOT, "users_comments.json")
        if os.path.exists(metadata_file):
            with open(metadata_file, "r", encoding="utf-8") as f:
                user_notes = json.loads(f.read()).get("user_notes", {})
                if not isinstance(user_notes, dict):
                    user_notes = {}
                for comment_index, note in user_notes.items():
                    # Pokaži samo uporabniške komentarje (ne admin opozoril)
                    if not note.get("is_admin", False):
                        comments_list.append(
                            {
                                "author": note.get("author"),
                                "email": note.get("email"),
                                "text": note.get("text"),
                                "date": (note.get("date") or "")[:16],
                                "movie_folder": "Splošno",
                                "movie_title": "Splošno",
                                "comment_index": comment_index,
                                "admin_response": note.get("admin_response"),
                                "current_alerts": None,
                            }
                        )

        for movie_folder, movie_data in all_films.items():
            user_notes = movie_data.get("user_notes", {})
            if not isinstance(user_notes, dict):
                continue

            for comment_index, note in user_notes.items():
                # Pokaži samo uporabniške komentarje (ne admin opozoril)
                if not note.get("is_admin", False):
                    comments_list.append(
                        {
                            "author": note.get("author"),
                            "email": note.get("email"),
                            "text": note.get("text"),
                            "date": (note.get("date") or "")[:16],
                            "movie_folder": movie_folder,
                            "movie_title": movie_data.get("title"),
                            "comment_index": comment_index,
                            "admin_response": note.get("admin_response"),
                        }
                    )

        return {"comments": comments_list}, 200

    except Exception as e:
        log.error(f"Napaka pri prejemanju komentarjev: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi"}, 500


@movies_bp.route("/movies/add-warning", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def add_warning():
    """Dodaj opozorilo na film (samo admin)"""
    if not is_current_admin_view(current_user):
        return {"status": "error", "message": "Dostop ni dovoljen"}, 403

    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        warning_text = data.get("text", "").strip()
        warning_type = data.get("type", "opozorilo")
        icon = ALERT_TYPES.get(warning_type)

        # Validacija
        if not movie_folder or movie_folder not in all_films:
            log.error(f"Neveljaven film za opozorilo: {movie_folder}")
            return {"status": "error", "message": "Film ne obstaja"}, 404

        if not warning_text or len(warning_text) < 3:
            return {
                "status": "error",
                "message": "Opozorilo mora biti dolgo vsaj 3 znake",
            }, 400

        if warning_type not in ALERT_TYPES:
            return {
                "status": "error",
                "message": f"Neznan tip opozorila: {warning_type}",
            }, 400

        # Priprava opozorila
        random_index = str(random.randint(1, 1000000))
        warning_obj = {
            "author": current_user.id,
            "text": warning_text,
            "date": datetime.now(timezone.utc).isoformat(),
            "type": warning_type,
            "icon": icon,
            "is_admin": True,
            "random_index": random_index,
        }

        # Branje metapodatkov
        metadata_file = os.path.join(
            FILMS_ROOT, movie_folder[1:], "readme.json"
        )

        with open(metadata_file, "r", encoding="utf-8") as f:
            movie_metadata = json.loads(f.read())

        if "user_notes" not in movie_metadata:
            movie_metadata["user_notes"] = {}

        # Dodaj opozorilo
        movie_metadata["user_notes"][random_index] = warning_obj

        # Shranjuj
        atomic_write_json(metadata_file, movie_metadata)

        # Posodobi in-memory podatke
        all_films[movie_folder]["user_notes"] = movie_metadata["user_notes"]

        log.info(
            f"Admin opozorilo '{warning_type}' dodano na film"
            f" {movie_folder} od {current_user.id}"
        )
        return {
            "status": "success",
            "message": "Opozorilo je bilo dodano",
        }, 200

    except Exception as e:
        log.error(f"Napaka pri dodajanju opozorila: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi"}, 500


@movies_bp.route("/movies/edit-warning", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def edit_warning():
    """Uredi opozorilo na filmu (samo admin)"""
    if not is_current_admin_view(current_user):
        return {"status": "error", "message": "Dostop ni dovoljen"}, 403

    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        warning_index = data.get("warningIndex")
        new_text = data.get("text", "").strip()
        new_type = data.get("type")
        new_icon = data.get("icon")

        # Validacija
        if not movie_folder or movie_folder not in all_films:
            return {"status": "error", "message": "Film ne obstaja"}, 404

        # Branje metapodatkov
        metadata_file = os.path.join(
            FILMS_ROOT, movie_folder[1:], "readme.json"
        )

        with open(metadata_file, "r", encoding="utf-8") as f:
            movie_metadata = json.loads(f.read())

        if (
            "user_notes" not in movie_metadata
            or warning_index not in movie_metadata["user_notes"].keys()
        ):
            return {"status": "error", "message": "Opozorilo ne obstaja"}, 404

        note = movie_metadata["user_notes"][warning_index]

        # Preverim da je admin opozorilo
        if not note.get("is_admin"):
            return {
                "status": "error",
                "message": "Lahko urediš samo admin opozorila",
            }, 403

        # Posodobi polja
        if new_text:
            note["text"] = new_text
        if new_type:
            note["type"] = new_type
        if new_icon:
            note["icon"] = new_icon
        note["edited_date"] = datetime.now(timezone.utc).isoformat()
        note["edited_by"] = current_user.id

        # Shranjuj
        atomic_write_json(metadata_file, movie_metadata)

        # Posodobi in-memory
        all_films[movie_folder]["user_notes"] = movie_metadata["user_notes"]

        log.info(f"Opozorilo na {movie_folder} je bilo spremenjeno")
        return {
            "status": "success",
            "message": "Opozorilo je bilo spremenjeno",
        }, 200

    except Exception as e:
        log.error(f"Napaka pri urejanju opozorila: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi"}, 500


@movies_bp.route("/movies/delete-warning", methods=["POST"])
@login_required
@serialized_json(lambda: os.path.join(FILMS_ROOT, ".updates.json"))
def delete_warning():
    """Izbriši opozorilo (samo admin)"""
    if not is_current_admin_view(current_user):
        return {"status": "error", "message": "Dostop ni dovoljen"}, 403

    try:
        data = json.loads(request.data)
        movie_folder = data.get("movieFolder")
        warning_index = data.get("warningIndex")

        # Validacija
        if not movie_folder or movie_folder not in all_films:
            return {"status": "error", "message": "Film ne obstaja"}, 404

        # Branje metapodatkov
        metadata_file = os.path.join(
            FILMS_ROOT, movie_folder[1:], "readme.json"
        )

        with open(metadata_file, "r", encoding="utf-8") as f:
            movie_metadata = json.loads(f.read())

        if (
            "user_notes" not in movie_metadata
            or warning_index not in movie_metadata["user_notes"].keys()
        ):
            return {"status": "error", "message": "Opozorilo ne obstaja"}, 404

        # Briši opozorilo
        deleted_note = movie_metadata["user_notes"].pop(warning_index)

        # Shranjuj
        atomic_write_json(metadata_file, movie_metadata)

        # Posodobi in-memory
        all_films[movie_folder]["user_notes"] = movie_metadata["user_notes"]

        log.info(
            f"Opozorilo '{deleted_note.get('text')}'"
            f" izbrisano z {movie_folder}"
        )
        return {
            "status": "success",
            "message": "Opozorilo je bilo izbrisano",
        }, 200

    except Exception as e:
        log.error(f"Napaka pri brisanju opozorila: {e}")
        return {"status": "error", "message": "Napaka pri obdelavi"}, 500


@movies_bp.get("/account/history")
@login_required
def watch_history():
    user_data = get_user_progress_data(current_user.id)
    watched = []
    for movie in all_films.values():
        keys = [
            _progress_key(
                os.path.join(movie["folder"].lstrip("/"), source["id"])
            )
            for source in movie_sources(movie)
        ]
        if not any(
            user_data.get(key, {}).get("last_play_time", 0) > 0
            or user_data.get(key, {}).get("total_play_time", 0) > 0
            for key in keys
        ):
            continue
        film = add_watch_info(movie, user_data)
        watched.append(
            {
                "title": film["title"],
                "folder": film["folder"],
                "watch_ratio": min(100, max(0, film["watch_ratio"])),
                "category": re.sub(r"^\d+[-_]?", "", film["group_folder"]),
            }
        )
    watched.sort(key=lambda film: film["title"].casefold())
    return render_template("watch_history.html", movies=watched)
