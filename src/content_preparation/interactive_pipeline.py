"""Interaktivni terminalski cevovod za pripravo novih filmov.

Za vsak film v `data/movies/0x-neurejeni-filmi` uporabnika vprašamo za
potrditev/izbiro na vsakem koraku (pretvorba videa, metapodatki, podnapisi,
poravnava, prevod). Preskočen ali končan korak/film vedno nadaljuje z
naslednjim.
"""

import json
import logging
from pathlib import Path

from security_storage import atomic_write_json

from .audio_preparation import process_audio_folders
from .browser_preview import (
    preview_and_confirm_alignment,
    show_subtitle_excerpts_gallery,
)
from .get_movie_metadata import MovieMetadata
from .media_tools import archive_original
from .subtitle_alignment import alignment_backup, finalize_alignment
from .subtitle_inventory import normalize_subtitles_interactive
from .subtitles import (
    DOWNLOADED_MARKER,
    apply_downloaded_alignment,
    extract_audio,
    get_subtitles,
    propose_alignment,
    translate,
)
from .subtitles.download_subtitles import parse_series_episode
from .subtitles.translate_subtitles import find_translation_progress
from .video_converter import convert_to_m3u8, convert_videos, get_videos_list

log = logging.getLogger(__name__)

INCOMING_FOLDER_NAME = "0x-neurejeni-filmi"


def ask_yes_no(prompt, default=True):
    suffix = "(Y/n)" if default else "(y/N)"
    answer = input(f"{prompt} {suffix}: ").strip().lower()
    if not answer:
        return default
    return answer in {"y", "yes", "d", "da", "ja"}


def _readme_path(folder):
    return Path(folder) / "readme.json"


def _load_readme(folder):
    path = _readme_path(folder)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_readme(folder, data):
    atomic_write_json(_readme_path(folder), data, mode=0o640)


def _mark_confirmed(folder, key):
    data = _load_readme(folder)
    data.setdefault("confirmed", {})[key] = True
    _save_readme(folder, data)


def _needs_subtitle_selection(folder):
    return len(list(folder.glob("*.srt"))) > 1


def _needs_alignment(folder):
    return any(folder.glob(f"*{DOWNLOADED_MARKER}.srt"))


def _needs_translation(folder):
    if find_translation_progress(folder):
        return True
    srts = list(folder.glob("*.srt"))
    if not srts:
        return False
    return not any(
        "slosubs" in path.name.lower()
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in {".srt", ".vtt"}
    )


def _has_existing_hls(folder):
    folder = Path(folder)
    return any(
        not any(
            part.startswith(".") for part in file.relative_to(folder).parts
        )
        for file in folder.rglob("master.m3u8")
    )


def step_convert_videos(folder):
    """KORAK 1: pretvorba videov (zbirka vs. združi v en mp4 + izvleci
    podnapise + pretvori v m3u8 se izvede kasneje v process_single_movie)."""
    videos = get_videos_list(folder)
    is_collection = ".collection" in folder.name.lower()
    if not videos:
        if _has_existing_hls(folder):
            log.info(
                f"ℹ️ HLS že obstaja za '{folder.name}', preskačem korak "
                "pretvorbe videa."
            )
            return folder, is_collection
        log.warning(f"⚠️ Ni video datotek v: {folder.name}")
        return None

    if len(videos) > 1 and not is_collection:
        is_collection = ask_yes_no(
            f"Mapa '{folder.name}' ima {len(videos)} video datotek - "
            "je to ZBIRKA (npr. risanke, epizode)?",
            default=False,
        )
        if is_collection:
            renamed = folder.with_name(f"{folder.name}.Collection")
            folder.rename(renamed)
            folder = renamed

    if not ask_yes_no(f"Pretvorim video datoteke za '{folder.name}'?"):
        log.info(f"⏭️ Preskočen film: {folder.name}")
        return None

    convert_videos(
        str(folder), collection=is_collection, merge=not is_collection
    )
    return folder, is_collection


def step_fetch_metadata(folder):
    """KORAK 2: pridobi/potrdi metapodatke (naslov, IMDb ID, opis ...)."""
    has_cached = _readme_path(folder).exists()
    if not has_cached:
        if not ask_yes_no(f"Pridobim metapodatke za '{folder.name}'?"):
            log.info("⏭️ Preskočen korak metapodatkov.")
            return None
    elif not ask_yes_no(
        f"Ponovno preverim/posodobim metapodatke za '{folder.name}'?",
        default=False,
    ):
        log.info("ℹ️ Uporabljam že obstoječe metapodatke.")

    # MovieMetadata ob obstoječem readme.json samo prebere keširane
    # podatke (brez novih vprašanj), zato lahko podnapise urejamo naprej
    # tudi, če uporabnik metapodatkov ni želel znova potrjevati.
    metadata = MovieMetadata(str(folder))
    if not metadata.imdb_id:
        log.info(
            "ℹ️ Brez potrjenega IMDb ID koraki s podnapisi ne bodo izvedeni."
        )
    return metadata


def step_check_download_subtitles(folder, metadata, video_path):
    """KORAK 3: preveri jezik podnapisov in po potrebi potegni manjkajoče."""
    is_slovenian = (
        "slosinh" in folder.name.lower() or "slovenski-filmi" in str(folder)
    )
    series_episode = parse_series_episode(folder.name) or parse_series_episode(
        Path(video_path).name
    )
    episode_options = (
        {
            "season_number": series_episode[0],
            "episode_number": series_episode[1],
        }
        if series_episode
        else {}
    )

    if is_slovenian:
        log.info("ℹ️ Samodejni prenos podnapisov ni potreben.")
        return
    present, _changes = normalize_subtitles_interactive(folder)
    ensubs_missing = "en" not in present
    slosubs_missing = "sl" not in present
    if not (ensubs_missing or slosubs_missing):
        log.info("ℹ️ Podnapisi so že v redu, samodejni prenos ni potreben.")
        return

    missing_langs = []
    if slosubs_missing:
        missing_langs.append("slovenski")
    if ensubs_missing:
        missing_langs.append("angleški")

    if not ask_yes_no(
        f"Manjkajo {' in '.join(missing_langs)} podnapisi za "
        f"'{folder.name}'. Potegnem manjkajoče?"
    ):
        log.info("⏭️ Preskočen prenos podnapisov.")
        return

    languages = (["sl"] if slosubs_missing else []) + (
        ["en"] if ensubs_missing else []
    )
    downloaded = get_subtitles(
        metadata.title,
        metadata.year,
        metadata.imdb_id,
        str(folder),
        languages=languages,
        **episode_options,
    )
    if downloaded:
        extract_audio(str(folder), str(video_path))


def step_select_subtitles(folder):
    """KORAK 4: grafično izberi, kateri podnapisi so pravi."""
    subtitle_files = sorted(folder.glob("*.srt"))
    if len(subtitle_files) <= 1:
        return
    if not ask_yes_no(
        f"Najdenih {len(subtitle_files)} podnapisov - grafično izberem, "
        "katere obdržimo?"
    ):
        return

    show_subtitle_excerpts_gallery(subtitle_files)
    for i, s in enumerate(subtitle_files, start=1):
        print(f"  {i}. {s.name}")
    choice = input(
        "Vnesi številke podnapisov za OBDRŽATI (npr. 1,3) ali Enter za vse: "
    ).strip()
    if not choice:
        return

    choices = [item.strip() for item in choice.split(",")]
    if not all(
        item.isdigit() and 1 <= int(item) <= len(subtitle_files)
        for item in choices
    ):
        log.warning("Neveljaven izbor; vsi podnapisi so ohranjeni.")
        return
    keep_indexes = {int(item) for item in choices}
    for i, s in enumerate(subtitle_files, start=1):
        if i not in keep_indexes:
            archive_original(s)
            vtt = s.with_suffix(".vtt")
            if vtt.exists():
                archive_original(vtt)
            log.info("Podnapis umaknjen v .originals: %s", s.name)


def step_align_subtitles(folder, video_path):
    """KORAK 5: poravnaj SAMO prenešene podnapise, ki še niso poravnani."""
    downloaded_srts = sorted(folder.glob(f"*{DOWNLOADED_MARKER}.srt"))
    if not downloaded_srts:
        return

    for srt in downloaded_srts:
        if alignment_backup(srt).exists():
            target = finalize_alignment(srt)
            log.info("✅ Že poravnan podnapis preimenovan: %s", target.name)
            continue
        if not ask_yes_no(
            f"Poravnam prenešene podnapise '{srt.name}' glede na govor v videu?"  # noqa: E501
        ):
            log.info(f"⏭️ Preskočena poravnava: {srt.name}")
            continue

        proposal = propose_alignment(str(folder), str(srt), str(video_path))
        if proposal is None:
            log.warning(f"⚠️ Premalo vrstic za poravnavo: {srt.name}")
            continue

        video_rel_path = video_path.relative_to(folder).as_posix()
        outcome = preview_and_confirm_alignment(
            folder, video_rel_path, proposal, srt.name
        )
        if outcome["confirmed"]:
            proposal["scale"] = outcome["scale"]
            proposal["shift"] = outcome["shift"]
            target = apply_downloaded_alignment(proposal, str(srt))
            log.info("✅ Poravnava potrjena: %s", target.name)
        else:
            log.info(f"⏭️ Poravnava preklicana: {srt.name}")


def step_translate_missing_slovenian(folder):
    """KORAK 6: prevedi podnapise, kjer manjka slovenski prevod."""
    progress = find_translation_progress(folder)
    if progress:
        source = progress[0]
        if not ask_yes_no(
            f"Nadaljujem prekinjeni prevod '{Path(source).name}'?"
        ):
            log.info("⏭️ Preskočeno nadaljevanje prevoda.")
            return False
        if not translate(source):
            log.error("Nadaljevanje prevoda ni uspelo: %s", source)
            return False
        return True

    srts = sorted(folder.glob("*.srt"))
    if not srts or any("slosubs" in s.name.lower() for s in srts):
        return

    source = next((s for s in srts if "slosubs" not in s.name.lower()), None)
    if not source:
        return

    if ask_yes_no(
        f"Manjka slovenski prevod - prevedem '{source.name}' v slovenščino?"
    ):
        try:
            translate(str(source))
        except Exception as e:
            log.error(f"❌ Napaka pri prevajanju: {e}")
    else:
        log.info("⏭️ Preskočeno prevajanje.")


def process_single_movie(folder):
    folder = Path(folder)
    print(f"\n{'=' * 60}\n🎬 {folder.name}\n{'=' * 60}")

    original_video_count = len(get_videos_list(folder))
    if find_translation_progress(folder):
        if not step_translate_missing_slovenian(folder):
            return

    result = step_convert_videos(folder)
    if result is None:
        return
    folder, is_collection = result

    videos = get_videos_list(folder)
    if not videos and not _has_existing_hls(folder):
        log.warning(f"⚠️ Ni video datotek po pretvorbi v: {folder.name}")
        return

    metadata = step_fetch_metadata(folder)
    if original_video_count > 1 and not is_collection:
        log.warning(
            "⚠️ Film ima več delov; podnapise uredi ročno: %s", folder.name
        )
        data = _load_readme(folder)
        data["subtitles_manual_required"] = True
        _save_readme(folder, data)

    # Podnapise lahko urejamo tudi, če je video že pretvorjen v HLS
    # (takrat surova video datoteka ne obstaja več).
    single_hls_dir = (
        metadata.video_files_m3u8[0]
        if metadata and len(metadata.video_files_m3u8) == 1
        else None
    )
    can_process_subtitles = (
        not is_collection
        and metadata
        and not _load_readme(folder).get("subtitles_manual_required", False)
        and (len(videos) == 1 or (not videos and single_hls_dir))
    )
    if can_process_subtitles:
        video_path = (
            videos[0] if videos else folder / single_hls_dir / "master.m3u8"
        )

        if metadata.imdb_id:
            step_check_download_subtitles(folder, metadata, video_path)
            _mark_confirmed(folder, "subtitles_checked")

            if _needs_subtitle_selection(folder):
                step_select_subtitles(folder)
                _mark_confirmed(folder, "subtitles_selected")

        if _needs_alignment(folder):
            step_align_subtitles(folder, video_path)
            _mark_confirmed(folder, "subtitles_aligned")

        if metadata.imdb_id and _needs_translation(folder):
            step_translate_missing_slovenian(folder)
            _mark_confirmed(folder, "subtitles_translated")
    else:
        log.info("ℹ️ Koraki s podnapisi se preskočijo (zbirka ali več videov).")

    for video in get_videos_list(folder):
        log.info(f"📦 Ustvarjam HLS (m3u8) za: {video.name}")
        if not convert_to_m3u8(str(video)):
            raise RuntimeError(f"HLS ni bil pripravljen: {video.name}")


def run_interactive_pipeline(
    films_root, *, include_audio=True, movie_folders=None, analyze_audio=False
):
    failures = 0
    if include_audio and ask_yes_no(
        "Obdelam zvočne datoteke (glasba/otroški radio)?"
    ):
        data_root = Path(films_root).parent
        summary = process_audio_folders(
            [data_root / "music", data_root / "radio-stories"],
            analyze=analyze_audio,
        )
        failures += summary["failed"]

    incoming_root = Path(films_root) / INCOMING_FOLDER_NAME
    if movie_folders is None:
        movie_folders = (
            sorted(
                f
                for f in incoming_root.iterdir()
                if f.is_dir() and not f.name.startswith(".")
            )
            if incoming_root.exists()
            else []
        )
    if not movie_folders:
        log.info("Ni novih filmov v %s", incoming_root)
    for index, folder in enumerate(movie_folders, 1):
        log.info("Film %s/%s: %s", index, len(movie_folders), folder.name)
        try:
            process_single_movie(folder)
        except Exception as error:
            # Batch boundary: record failure, then process the next film.
            failures += 1
            log.exception("Napaka pri obdelavi %s: %s", folder.name, error)
    log.info(
        "Priprava zaključena. Napake: %s. Podrobnosti so v izpisu zgoraj.",
        failures,
    )
    return failures
