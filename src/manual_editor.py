import glob
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse

import yt_dlp
from ffmpeg_normalize import FFmpegNormalize
from flask import (
    Flask,
    g,
    jsonify,
    render_template,
    request,
    send_from_directory,
)
from flask_compress import Compress
from flask_wtf.csrf import CSRFProtect
from mutagen.easyid3 import EasyID3
from mutagen.mp3 import MP3, HeaderNotFoundError

from content_preparation.audio_preparation import convert_mp3_to_hls
from content_preparation.media_tools import archive_original, audio_hls_ready
from content_preparation.subtitle_inventory import (
    SubtitleSelectionRequiredError,
    normalize_subtitles,
)
from content_preparation.subtitles.download_subtitles import (
    get_subtitles,
    parse_series_episode,
)
from content_preparation.subtitles.rescale_captions import extract_audio
from content_preparation.subtitles.translate_subtitles import translate
from content_preparation.video_converter import convert_to_m3u8, convert_videos
from security_storage import atomic_write_json
from utils import safe_path

_preparation_lock = threading.Lock()

app = Flask(__name__, static_url_path="/static", static_folder="static")
app.secret_key = os.getenv("FLASK_KEY") or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=1024 * 1024,
    TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
)


@app.before_request
def require_local_request():
    """Keep this file-management tool on the local SSH tunnel only."""
    try:
        local_client = ipaddress.ip_address(
            request.remote_addr or ""
        ).is_loopback
    except ValueError:
        local_client = False
    if not local_client:
        return jsonify({"error": "Local access required"}), 403

    # A malicious website can target localhost; do not trust forwarded headers
    # or allow a browser to invoke the editor from another origin.
    if request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
        return jsonify({"error": "Cross-site access denied"}), 403
    origin = request.headers.get("Origin")
    if origin is not None and origin != request.host_url.rstrip("/"):
        return jsonify({"error": "Cross-origin access denied"}), 403
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not _preparation_lock.acquire(blocking=False):
            return jsonify(
                {
                    "status": "error",
                    "message": "Priprava že poteka. Počakaj, da se zaključi.",
                }
            ), 409
        g.preparation_lock_held = True
    return None


@app.teardown_request
def release_preparation_lock(_error=None):
    if g.pop("preparation_lock_held", False):
        _preparation_lock.release()


CSRFProtect(app)
Compress(app)

MUSIC_FOLDER = "data/music"
INCOMING_MUSIC_FOLDER = f"{MUSIC_FOLDER}/Neurejena-glasba"
INCOMING_VIDEO_FOLDER = "data/memes/Neurejeni-videi"
REPO_ROOT = Path(__file__).resolve().parents[1]
MUSIC_FOLDER_ABS = REPO_ROOT / "data" / "music"
INCOMING_VIDEO_FOLDER_ABS = REPO_ROOT / "data" / "memes" / "Neurejeni-videi"
INCOMING_MOVIE_FOLDER = "data/movies/0x-neurejeni-filmi"
INCOMING_MOVIE_FOLDER_ABS = (
    REPO_ROOT / "data" / "movies" / "0x-neurejeni-filmi"
)
MOVIE_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".vob", ".webm")


def _format_duration(total_seconds):
    total_seconds = int(total_seconds or 0)
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


def _normalize_track_id(track_ref):
    track_id = str(track_ref or "").replace("\\", "/").strip("/")
    if track_id.endswith("/index.m3u8"):
        return track_id[: -len("/index.m3u8")]
    if track_id.endswith(".mp3"):
        return track_id[:-4]
    return track_id


def _resolve_track_paths(track_ref):
    track_id = _normalize_track_id(track_ref)
    base_path = Path(safe_path(MUSIC_FOLDER, track_id))
    return {
        "track_id": track_id,
        "hls_dir": base_path,
        "hls_playlist": base_path / "index.m3u8",
        "hls_metadata": base_path / "metadata.json",
        "mp3_path": Path(safe_path(MUSIC_FOLDER, f"{track_id}.mp3")),
    }


def normalize_mp3_file(input_path):
    normalizer = FFmpegNormalize(
        target_level=-16,
        true_peak=-1.0,
        loudness_range_target=20.0,
        sample_rate=44100,
        audio_codec="libmp3lame",
        extra_output_options=[
            "-map_metadata",
            "0",
            "-id3v2_version",
            "3",
            "-b:a",
            "320k",
        ],
        print_stats=False,
    )
    output_path = f"{input_path}.normalized.mp3"
    normalizer.add_media_file(input_path, output_path)
    normalizer.run_normalization()
    os.replace(output_path, input_path)


def _slugify_part(value, fallback="track"):
    text = str(value or "").strip()
    if not text:
        text = fallback

    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-")
    return cleaned.lower() or fallback


def _is_unique_hls_dir_name(folder_name):
    pattern = r"^[a-z0-9-]+_[a-z0-9-]+[-_][0-9a-f]{6}$"
    return bool(re.match(pattern, folder_name))


def _read_hls_dir_metadata(hls_dir: Path):
    metadata_path = hls_dir / "metadata.json"
    if not metadata_path.exists():
        return {}
    try:
        with open(metadata_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _build_unique_hls_output_dir(mp3_file: Path):
    title = mp3_file.stem
    artist = ""

    try:
        audio = MP3(str(mp3_file), ID3=EasyID3)
        title = (audio.get("title") or [title])[0]
        artist = (audio.get("artist") or [""])[0]
    except (HeaderNotFoundError, Exception):
        pass

    base_name = "_".join(
        [
            _slugify_part(artist, fallback="artist"),
            _slugify_part(title, fallback="track"),
        ]
    )

    # Reuse existing conversion for the same source metadata. A new random
    # directory here creates duplicate HLS copies on every editor run.
    existing_hls = mp3_file.parent.glob(f"{base_name}*/*index.m3u8")
    for index_file in sorted(existing_hls):
        metadata = _read_hls_dir_metadata(index_file.parent)
        if (
            metadata.get("title") == title
            and metadata.get("artist", "") == artist
        ):
            return index_file.parent

    while True:
        token = secrets.token_hex(3)
        candidate = mp3_file.parent / f"{base_name}-{token}"
        if not candidate.exists():
            return candidate


def _build_unique_hls_dir_from_values(parent_dir: Path, title, artist):
    base_name = "_".join(
        [
            _slugify_part(artist, fallback="artist"),
            _slugify_part(title, fallback="track"),
        ]
    )

    while True:
        token = secrets.token_hex(3)
        candidate = parent_dir / f"{base_name}_{token}"
        if not candidate.exists():
            return candidate


def rename_existing_incoming_hls_dirs():
    """Ob zagonu enkratno preimenuje stare HLS mape v novo unikatno shemo."""
    root = Path(INCOMING_MUSIC_FOLDER)
    if not root.exists():
        return

    for index_file in sorted(root.rglob("index.m3u8")):
        hls_dir = index_file.parent
        if _is_unique_hls_dir_name(hls_dir.name):
            continue

        metadata = _read_hls_dir_metadata(hls_dir)
        title = metadata.get("title") or hls_dir.name
        artist = metadata.get("artist") or ""
        target_dir = _build_unique_hls_dir_from_values(
            hls_dir.parent,
            title,
            artist,
        )

        try:
            hls_dir.rename(target_dir)
            print(f"Preimenovana HLS mapa: {hls_dir} -> {target_dir}")
        except Exception as e:
            print(f"NAPAKA pri preimenovanju HLS mape {hls_dir}: {e}")


def process_incoming_music_folder(folder_path=None):
    """Normalizira MP3 in jih pretvori v HLS (index.m3u8 + metadata.json)."""
    root = Path(folder_path or INCOMING_MUSIC_FOLDER)
    if not root.exists():
        return

    failures = []
    for mp3_file in sorted(root.rglob("*.mp3")):
        output_directory = mp3_file.with_suffix("")
        if audio_hls_ready(output_directory):
            continue
        # Original MP3 stays available for tags, playback and recovery.
        if not convert_mp3_to_hls(str(mp3_file), str(output_directory)):
            failures.append(mp3_file.name)
    return failures


def download_playlist(playlist_url, get_video=False, include_subtitles=False):
    if get_video:
        incoming_folder = INCOMING_VIDEO_FOLDER
    else:
        incoming_folder = INCOMING_MUSIC_FOLDER
    if not os.path.exists(incoming_folder):
        os.makedirs(incoming_folder)
    ydl_opts = {
        "ignoreerrors": True,
        "outtmpl": f"{incoming_folder}/%(playlist_title)s/%(playlist_index)s - %(title)s.%(ext)s",
        "postprocessors": [
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
            },
            {
                "key": "EmbedThumbnail",
            },
        ],
        "writethumbnail": True,
        "quiet": False,
        "no_warnings": True,
        # DODAJ TE DVE VRSTICI:
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "web"],
            }
        },
    }
    # Konfiguracija za yt-dlp
    if get_video:
        ydl_opts["format"] = "bestvideo+bestaudio/best"
        ydl_opts["merge_output_format"] = "mp4"
        ydl_opts["writesubtitles"] = include_subtitles
        ydl_opts["subtitleslangs"] = ["sl", "en"]
        ydl_opts["writeautomaticsubtitles"] = False
    else:
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ] + ydl_opts["postprocessors"]

    print(f"Začenjam analizo playliste: {playlist_url}")
    print("To lahko traja nekaj trenutkov ...")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
        try:
            # extract_info s download=True dejansko sproži prenos
            info = ydl.extract_info(playlist_url, download=True)
            if not info:
                print("\n❌ Posnetek ali playlista ni na voljo.")
                return False

            # Pridobimo ime playliste za izpis na koncu
            playlist_title = info.get("title", "Neznana playlista")
            print(
                "\n✅ Končano! Glasba je shranjena v mapi:"
                f" {incoming_folder}/{playlist_title}"
            )

        except Exception as e:
            print(f"\n❌ Prišlo je do napake: {e}")
            return False

    if get_video:
        return True

    failures = process_incoming_music_folder(INCOMING_MUSIC_FOLDER)
    print("\nPrenos končan. Izvorni MP3 so ohranjeni.")
    return not failures


def get_current_metadata(track_ref):
    paths = _resolve_track_paths(track_ref)
    track_id = paths["track_id"]
    default_title = track_id.split("/")[-1] if track_id else ""

    metadata = {
        "title": default_title,
        "artist": "",
        "album": "",
        "filename": track_id,
        "folder": "/".join(track_id.split("/")[:-1]),
        "duration": "0:00",
        "play_path": f"{track_id}/index.m3u8",
        "delete_path": track_id,
    }

    if paths["hls_metadata"].exists():
        try:
            with open(paths["hls_metadata"], "r", encoding="utf-8") as f:
                hls_data = json.load(f)
            metadata["title"] = hls_data.get("title") or metadata["title"]
            metadata["artist"] = hls_data.get("artist") or ""
            metadata["album"] = hls_data.get("album") or ""
            metadata["duration"] = _format_duration(hls_data.get("duration"))
            return metadata
        except Exception:
            pass

    if paths["mp3_path"].exists():
        try:
            audio = MP3(str(paths["mp3_path"]), ID3=EasyID3)
            metadata["title"] = ", ".join(
                audio.get("title") or [default_title]
            )
            metadata["artist"] = ", ".join(audio.get("artist") or [])
            metadata["album"] = ", ".join(audio.get("album") or [])
            metadata["duration"] = _format_duration(
                int(getattr(getattr(audio, "info", None), "length", 0))
            )
            metadata["play_path"] = f"{track_id}.mp3"
            return metadata
        except (HeaderNotFoundError, Exception):
            pass

    return metadata


def list_incoming_music_tracks():
    incoming_root = Path(INCOMING_MUSIC_FOLDER)
    music_root = Path(MUSIC_FOLDER)
    tracks = {}

    if incoming_root.exists():
        for playlist in sorted(incoming_root.rglob("index.m3u8")):
            track_id = playlist.parent.relative_to(music_root).as_posix()
            tracks[track_id] = get_current_metadata(track_id)

        for mp3_file in sorted(incoming_root.rglob("*.mp3")):
            track_id = (
                mp3_file.relative_to(music_root).with_suffix("").as_posix()
            )
            tracks.setdefault(track_id, get_current_metadata(track_id))

    return sorted(
        tracks.values(),
        key=lambda x: (
            x.get("folder", "").lower(),
            x.get("artist", "").lower(),
            x.get("album", "").lower(),
            x.get("title", "").lower(),
        ),
    )


def update_values(music_file, title, artist, album):
    paths = _resolve_track_paths(music_file)
    track_exists = paths["mp3_path"].exists() or paths["hls_dir"].exists()
    if not track_exists:
        raise FileNotFoundError("Datoteka ne obstaja")

    if paths["mp3_path"].exists():
        audio = MP3(str(paths["mp3_path"]), ID3=EasyID3)
        audio["title"] = title.strip()
        audio["artist"] = artist.strip()
        audio["album"] = album.strip()
        audio.save()

    metadata_payload = _read_hls_dir_metadata(paths["hls_dir"])
    metadata_payload.update(
        {
            "title": title.strip(),
            "artist": artist.strip(),
            "album": album.strip(),
            "duration": metadata_payload.get("duration", 0),
        }
    )
    current = get_current_metadata(paths["track_id"])
    try:
        mm, ss = (current.get("duration") or "0:00").split(":", 1)
        metadata_payload["duration"] = int(mm) * 60 + int(ss)
    except Exception:
        metadata_payload["duration"] = 0

    paths["hls_dir"].mkdir(parents=True, exist_ok=True)
    atomic_write_json(paths["hls_metadata"], metadata_payload, mode=0o640)

    return {"status": "ok", "message": "Podatki uspešno shranjeni!"}


@app.route("/")
def index():
    return render_template(
        "music_editor.html",
        music=list_incoming_music_tracks(),
    )


@app.route("/api/music/list")
def music_list():
    return jsonify({"status": "ok", "music": list_incoming_music_tracks()})


@app.route("/api/music/prepare", methods=["POST"])
def prepare_music():
    failures = process_incoming_music_folder() or []
    if failures:
        return jsonify(
            {
                "status": "error",
                "message": "Niso pripravljene: " + ", ".join(failures),
            }
        ), 500
    return jsonify(
        {
            "status": "ok",
            "message": (
                "HLS pripravljen. Obstoječi HLS preskočeni; MP3 ohranjeni."
            ),
        }
    )


@app.route("/music/file/<path:filename>")
def song(filename):
    decoded_filename = unquote(filename)
    full_path = safe_path(str(MUSIC_FOLDER_ABS), decoded_filename)
    relative_path = os.path.relpath(full_path, str(MUSIC_FOLDER_ABS))
    return send_from_directory(
        str(MUSIC_FOLDER_ABS),
        relative_path,
        conditional=True,
    )


@app.route("/api/videos/list")
def list_incoming_videos():
    files = [
        os.path.relpath(f, INCOMING_VIDEO_FOLDER)
        for f in glob.iglob(f"{INCOMING_VIDEO_FOLDER}/**/*.*", recursive=True)
        if f.lower().endswith((".mp4", ".webm", ".mov", ".mkv"))
    ]
    files = sorted(files)
    return jsonify({"status": "ok", "files": files})


@app.route("/video/file/<path:filename>")
def incoming_video_file(filename):
    decoded_filename = unquote(filename)
    full_path = safe_path(str(INCOMING_VIDEO_FOLDER_ABS), decoded_filename)
    relative_path = os.path.relpath(
        full_path,
        str(INCOMING_VIDEO_FOLDER_ABS),
    )

    mimetype = None
    lower_name = decoded_filename.lower()
    if lower_name.endswith(".mp4"):
        mimetype = "video/mp4"
    elif lower_name.endswith(".webm"):
        mimetype = "video/webm"
    elif lower_name.endswith(".mov"):
        mimetype = "video/quicktime"
    elif lower_name.endswith(".mkv"):
        mimetype = "video/x-matroska"

    response = send_from_directory(
        str(INCOMING_VIDEO_FOLDER_ABS),
        relative_path,
        mimetype=mimetype,
        conditional=True,
    )
    response.headers["Accept-Ranges"] = "bytes"
    return response


def _movie_folder(folder_name):
    folder = safe_path(str(INCOMING_MOVIE_FOLDER_ABS), folder_name)
    if not os.path.isdir(folder):
        raise ValueError("Movie folder does not exist")
    return Path(folder)


def _movie_payload(folder):
    videos = sorted(
        path.name
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in MOVIE_EXTENSIONS
    )
    subtitles = sorted(
        path.name
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in (".srt", ".vtt")
    )
    return {
        "folder": str(folder.relative_to(INCOMING_MOVIE_FOLDER_ABS)),
        "name": folder.name,
        "videos": videos,
        "subtitles": subtitles,
        "is_collection": ".collection" in folder.name.lower(),
        "metadata": _saved_movie_metadata(folder),
    }


@app.route("/movie/file/<path:filename>")
def incoming_movie_file(filename):
    path = safe_path(str(INCOMING_MOVIE_FOLDER_ABS), filename)
    relative = Path(path).relative_to(INCOMING_MOVIE_FOLDER_ABS)
    return send_from_directory(
        INCOMING_MOVIE_FOLDER_ABS, relative.as_posix(), conditional=True
    )


@app.route("/api/movies/incoming")
def list_incoming_movies():
    movies = []
    for folder in sorted(INCOMING_MOVIE_FOLDER_ABS.rglob("*")):
        if any(
            part.startswith(".")
            for part in folder.relative_to(INCOMING_MOVIE_FOLDER_ABS).parts
        ):
            continue
        if not folder.is_dir() or not any(
            path.suffix.lower() in MOVIE_EXTENSIONS
            for path in folder.iterdir()
        ):
            continue
        movies.append(_movie_payload(folder))
    return jsonify({"status": "ok", "movies": movies})


_MOVIE_FIELDS = {
    "title": "Title",
    "original_title": "OriginalTitle",
    "year": "Year",
    "plot": "Plot",
    "genres": "Genres",
    "players": "Players",
    "imdb_id": "imdb_id",
}


def _saved_movie_metadata(folder):
    readme = folder / "readme.json"
    if not readme.exists():
        return {}
    saved = json.loads(readme.read_text(encoding="utf-8"))
    return {
        key: saved.get(field, [] if key == "genres" else "")
        for key, field in _MOVIE_FIELDS.items()
    }


@app.route("/api/movies/metadata", methods=["POST"])
def movie_metadata():
    try:
        from content_preparation.get_movie_metadata import (
            lookup_movie_metadata,
        )

        data = request.get_json()
        folder = _movie_folder(data.get("folder"))
        imdb_id = str(data.get("imdb_id", "")).strip()
        if not re.fullmatch(r"tt\d{7,10}", imdb_id):
            raise ValueError(
                "Vnesi IMDb ID oblike tt1234567 ali podatke izpolni ročno."
            )
        metadata = lookup_movie_metadata(folder, imdb_id)
        return jsonify({"status": "ok", "metadata": metadata})
    except (ValueError, OSError) as error:
        return jsonify({"status": "error", "message": str(error)}), 400


@app.route("/api/movies/subtitles/download", methods=["POST"])
def download_movie_subtitles():
    renames = {}
    try:
        data = request.json
        folder = _movie_folder(data.get("folder"))
        videos = sorted(
            path
            for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in MOVIE_EXTENSIONS
        )
        if (
            data.get("mode") == "collection"
            or ".collection" in folder.name.lower()
        ):
            return jsonify(
                status="ok",
                downloaded=False,
                message="Zbirke ne potrebujejo podnapisov; prenos je preskočen.",
            )
        if len(videos) != 1:
            return jsonify(
                status="ok",
                downloaded=False,
                message="Film ima več delov ali nima videa; podnapise uredi ročno.",
            )
        metadata = data.get("metadata") or _saved_movie_metadata(folder)
        languages = data.get("languages") or ["sl", "en"]
        if not isinstance(languages, list) or not set(languages) <= {
            "sl",
            "en",
        }:
            raise ValueError("Podprta jezika: sl, en.")
        try:
            present, renames = normalize_subtitles(
                folder, data.get("subtitle_selection")
            )
        except SubtitleSelectionRequiredError as error:
            return jsonify(
                status="selection_required",
                groups=error.groups,
            )
        missing = [
            language for language in languages if language not in present
        ]
        if not missing:
            return jsonify(
                status="ok",
                downloaded=False,
                renames=renames,
                message="Podnapisi za izbrane jezike že obstajajo.",
            )
        imdb_id = str(metadata.get("imdb_id", "")).strip()
        if not re.fullmatch(r"tt\d{7,10}", imdb_id):
            raise ValueError("Za prenos podnapisov najprej vnesi IMDb ID.")
        episode = parse_series_episode(folder.name) or parse_series_episode(
            videos[0].name
        )
        episode_options = (
            {
                "season_number": episode[0],
                "episode_number": episode[1],
            }
            if episode
            else {}
        )
        downloaded = get_subtitles(
            metadata.get("title", folder.name),
            metadata.get("year", ""),
            imdb_id,
            str(folder),
            languages=missing,
            **episode_options,
        )
        if downloaded:
            extract_audio(str(folder), str(videos[0]))
        return jsonify(
            status="ok", downloaded=bool(downloaded), renames=renames
        )
    except Exception as e:
        return jsonify(
            {"status": "error", "message": str(e), "renames": renames}
        ), 400


@app.route("/api/movies/subtitles/translate", methods=["POST"])
def translate_movie_subtitles():
    try:
        data = request.json
        folder = _movie_folder(data.get("folder"))
        translated = []
        for filename in data.get("files", []):
            subtitle = Path(safe_path(str(folder), filename))
            if subtitle.suffix.lower() != ".srt" or subtitle.parent != folder:
                raise ValueError("Invalid subtitle file")
            result = translate(str(subtitle))
            if result:
                translated.append(Path(result["output_file"]).name)
        return jsonify({"status": "ok", "translated": translated})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 400


@app.route("/api/movies/process", methods=["POST"])
def process_incoming_movie():
    try:
        data = request.json
        folder = _movie_folder(data.get("folder"))
        mode = data.get("mode")
        if mode not in {"merge", "collection"}:
            raise ValueError("Izberi združitev ali zbirko.")
        metadata = data.get("metadata") or {}
        if (
            not isinstance(metadata, dict)
            or not str(metadata.get("title", "")).strip()
        ):
            raise ValueError("Naslov filma je obvezen.")
        if metadata:
            readme = folder / "readme.json"
            current = (
                json.loads(readme.read_text(encoding="utf-8"))
                if readme.exists()
                else {}
            )
            current.update(
                {
                    "Title": metadata.get("title", "").strip(),
                    "OriginalTitle": metadata.get(
                        "original_title", ""
                    ).strip(),
                    "Year": str(metadata.get("year", "")).strip(),
                    "Plot": metadata.get("plot", "").strip(),
                    "Genres": metadata.get("genres", []),
                    "Players": metadata.get("players", ""),
                    "imdb_id": metadata.get("imdb_id", "").strip(),
                }
            )
            atomic_write_json(readme, current, mode=0o640)

        selected_subtitles = set(data.get("subtitles") or [])
        for subtitle in folder.iterdir():
            if (
                subtitle.is_file()
                and subtitle.suffix.lower() in (".srt", ".vtt")
                and subtitle.name not in selected_subtitles
            ):
                archive_original(subtitle)

        if mode == "collection" and ".collection" not in folder.name.lower():
            target_folder = folder.with_name(f"{folder.name}.Collection")
            folder.rename(target_folder)
            folder = target_folder
        videos = convert_videos(
            str(folder), merge=mode == "merge", collection=mode == "collection"
        )
        if not videos:
            raise RuntimeError(
                "Ni videov za pretvorbo. Preveri mapo in izpis v terminalu."
            )
        hls_files = []
        for video in videos:
            if not convert_to_m3u8(str(video)):
                raise RuntimeError(
                    f"Pretvorba ni uspela: {Path(video).name}. "
                    "Izvor je ohranjen."
                )
            hls_files.append(Path(video).stem)
        return jsonify(
            {"status": "ok", "hls": hls_files, "folder": folder.name}
        )
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/videos/editor")
def videos_editor():
    return render_template("video_editor.html")


@app.route("/api/videos/delete", methods=["DELETE"])
def delete_incoming_video():
    try:
        data = request.json
        filename = data.get("filename")

        if not filename:
            return (
                jsonify(
                    {"status": "error", "message": "Filename is required"}
                ),
                400,
            )

        try:
            path = safe_path(INCOMING_VIDEO_FOLDER, filename)
        except ValueError:
            return (
                jsonify({"status": "error", "message": "Invalid filename"}),
                400,
            )

        if not os.path.exists(path):
            return (
                jsonify({"status": "error", "message": "File does not exist"}),
                404,
            )

        os.remove(path)
        return jsonify({"status": "ok", "message": "File removed"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/videos/accept", methods=["POST"])
def accept_incoming_video():
    try:
        data = request.json
        filename = data.get("filename")

        if not filename:
            return (
                jsonify(
                    {"status": "error", "message": "Filename is required"}
                ),
                400,
            )

        try:
            src_path = safe_path(INCOMING_VIDEO_FOLDER, filename)
        except ValueError:
            return (
                jsonify({"status": "error", "message": "Invalid filename"}),
                400,
            )

        if not os.path.exists(src_path):
            return (
                jsonify({"status": "error", "message": "File does not exist"}),
                404,
            )

        # Target folder for accepted memes
        target_folder = "data/memes"
        os.makedirs(target_folder, exist_ok=True)

        base_name = os.path.basename(filename)
        dest_path = os.path.join(target_folder, base_name)

        # Avoid overwriting existing files
        name, ext = os.path.splitext(base_name)
        counter = 1
        while os.path.exists(dest_path):
            dest_path = os.path.join(target_folder, f"{name}-{counter}{ext}")
            counter += 1

        shutil.move(src_path, dest_path)

        return jsonify(
            {
                "status": "ok",
                "message": "File accepted",
                "new_filename": os.path.relpath(dest_path, target_folder),
            }
        )
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/music/update", methods=["POST"])
def update_music_metadata():
    try:
        data = request.json
        music_file = data.get("filename")

        if not music_file:
            return (
                jsonify(
                    {"status": "error", "message": "Filename je obavezen"}
                ),
                400,
            )

        try:
            # Posodabljamo metapodatke
            update_values(
                music_file=music_file,
                title=data.get("title", ""),
                artist=data.get("artist", ""),
                album=data.get("album", ""),
            )
        except FileNotFoundError as e:
            return jsonify({"status": "error", "message": str(e)}), 404

        print(f"Updated: {music_file}")

        return jsonify(
            {
                "status": "ok",
                "message": "Metapodatki uspešno posodobljeni",
                "metadata": get_current_metadata(music_file),
            }
        )
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/music/delete", methods=["DELETE"])
def delete_music_file():
    try:
        data = request.json
        music_file = data.get("filename")

        if not music_file:
            return (
                jsonify(
                    {"status": "error", "message": "Filename je obavezen"}
                ),
                400,
            )

        try:
            paths = _resolve_track_paths(music_file)
        except ValueError:
            return (
                jsonify({"status": "error", "message": "Neveljavna datoteka"}),
                400,
            )

        removed_any = False
        if paths["hls_dir"].exists() and paths["hls_dir"].is_dir():
            shutil.rmtree(paths["hls_dir"])
            removed_any = True
        if paths["mp3_path"].exists() and paths["mp3_path"].is_file():
            os.remove(paths["mp3_path"])
            removed_any = True

        if not removed_any:
            return (
                jsonify({"status": "error", "message": "Datoteka ne obstaja"}),
                404,
            )

        print(f"Removed: {paths['track_id']}")

        return jsonify(
            {
                "status": "ok",
                "message": "Datoteka je bila uspešno izbrisana",
            }
        )
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/music/download-yt", methods=["POST"])
def download_yt_music():
    try:
        data = request.json
        yt_url = data.get("url")

        if not yt_url:
            return (
                jsonify({"status": "error", "message": "URL je obavezen"}),
                400,
            )

        parsed = urlparse(yt_url)
        if parsed.scheme != "https" or parsed.hostname not in {
            "youtube.com",
            "www.youtube.com",
            "music.youtube.com",
            "youtu.be",
        }:
            return jsonify(
                {
                    "status": "error",
                    "message": "Vnesi povezavo HTTPS na YouTube.",
                }
            ), 400

        success = download_playlist(yt_url)

        if not success:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": (
                            "Napaka pri prenašanju. Preveri, ali "
                            "je YT-DL pravilno nameščen."
                        ),
                    }
                ),
                500,
            )

        print("Uspešno preneseno")

        return jsonify(
            {
                "status": "ok",
                "message": "Uspešno preneseno",
            }
        )
    except Exception as e:
        print(f"Napaka pri YouTube prenašanju: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


if __name__ == "__main__":
    for url in []:
        download_playlist(url, True, include_subtitles=True)
    # Opening the editor never renames or converts a library automatically.
    os.chdir(REPO_ROOT)
    app.run(host="127.0.0.1", port=8080, debug=False)
