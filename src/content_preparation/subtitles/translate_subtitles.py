import json
import logging
import os
from pathlib import Path

import chardet
import gemini_srt_translator as gst
import pysrt
from langdetect import detect

from ..helpers import remove
from ..subtitle_encoding import convert_srt_to_vtt
from .rolling_captions import _srt_to_vtt_content, clean_rolling_srt

log = logging.getLogger(__name__)

GEMINI_API_KEY = os.getenv("GEMINI_TOKEN")

gst.gemini_api_key = GEMINI_API_KEY


def find_translation_progress(folder):
    """Find an unfinished Slovenian translation and its original input path."""
    folder = Path(folder).resolve()
    matches = []
    for progress in sorted(folder.glob("*.progress")):
        try:
            data = json.loads(progress.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(
                f"Napredka {progress.name} ni mogoče prebrati."
            ) from error
        if not isinstance(data, dict):
            raise ValueError(f"Neveljavna datoteka napredka: {progress.name}.")
        output = data.get("output_file")
        if not isinstance(output, str):
            raise ValueError(f"Manjka izhod v datoteki {progress.name}.")
        if Path(output).name.lower() != "subtitles-slosubs-auto.srt":
            continue
        source = data.get("input_file")
        line = data.get("line")
        if (
            not isinstance(source, str)
            or not isinstance(line, int)
            or isinstance(line, bool)
            or line < 1
            or Path(source).resolve().parent != folder
            or Path(source).resolve().with_suffix(".progress") != progress
            or Path(output).resolve() != folder / "subtitles-SloSubs-auto.srt"
        ):
            raise ValueError(
                f"Neveljaven napredek prevajanja: {progress.name}."
            )
        if not Path(source).is_file():
            raise ValueError(
                f"Izvirnik za {progress.name} ne obstaja: {source}"
            )
        if line > 1:
            if not Path(output).is_file():
                raise ValueError(
                    f"Delni prevod za {progress.name} ne obstaja."
                )
            original = pysrt.open(source, encoding="utf-8")
            translated = pysrt.open(output, encoding="utf-8")
            if len(original) != len(translated) or line > len(original):
                raise ValueError(
                    f"Podnapisi se ne ujemajo z napredkom {progress.name}."
                )
        matches.append((source, line))
    if len(matches) > 1:
        raise ValueError(f"Več nedokončanih prevodov v {folder}.")
    return matches[0] if matches else None


def detect_srt_lang(input_srt_file):
    # Preverimo kodiranje vhodne datoteke
    with open(input_srt_file, "rb") as file:
        vsebina = file.read()
        rezultat = chardet.detect(vsebina)
        trenutna_kodna_tabela = rezultat["encoding"]

    # Preberemo vsebino v pravilnem kodiranju
    with open(input_srt_file, "r", encoding=trenutna_kodna_tabela) as file:
        tekst = file.read()

    if trenutna_kodna_tabela != "utf-8":
        with open(input_srt_file, "w", encoding="utf-8") as file:
            file.write(tekst)

    # Zaznaj jezik podnapisov
    detected_lang = detect(tekst)
    return detected_lang, tekst


def build_description(folder):
    parts = [
        "Filmski podnapisi. Naravna pogovorna knjižna slovenščina, "
        "pravilni skloni in spol, dosledno tikanje ali vikanje glede "
        "na odnos med osebami. Lastnih imen ne prevajaj."
    ]
    try:
        with open(Path(folder) / "readme.json", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return parts[0]

    title = meta.get("OriginalTitle") or meta.get("Title")
    if title:
        year = f" ({meta['Year']})" if meta.get("Year") else ""
        parts.append(f"Film: {title}{year}.")
    if meta.get("Genres"):
        parts.append(f"Žanr: {', '.join(meta['Genres'])}.")
    plot = meta.get("Plot")
    if plot:
        parts.append(f"Vsebina: {plot}")
    return " ".join(parts)


def translate(
    input_srt_file,
    target_language="sl",
    target_language_short_name="Slo",
    target_language_long_name="Slovenian",
    retry=3,
):
    try:
        progress = find_translation_progress(Path(input_srt_file).parent)
        if progress and progress[0] != input_srt_file:
            raise ValueError(
                "Pot izvirnika se ne ujema s shranjenim napredkom."
            )
        detected_lang, tekst = detect_srt_lang(input_srt_file)
        if progress and detected_lang == target_language:
            raise ValueError(
                "Jezik izvirnika se ujema s ciljnim jezikom; "
                "preveri shranjeni napredek."
            )
        if detected_lang == target_language:
            log.info("✅ Podnapisi so že v ciljnem jeziku.")
            output_srt_file = input_srt_file.replace(
                ".srt", f"-{target_language_short_name}Subs.srt"
            )
            with open(output_srt_file, "w", encoding="utf-8") as file:
                file.write(tekst)
            remove(input_srt_file)
        else:
            log.info(
                f"🌍 Prevajam {input_srt_file} iz {detected_lang}"
                f" v {target_language} ...\n\n\n\n\n\n\n"
            )
            gst.gemini_api_key = GEMINI_API_KEY
            gst.target_language = target_language_long_name
            gst.input_file = input_srt_file
            # file name
            output_srt_file = str(
                (
                    Path(input_srt_file).parent
                    / f"subtitles-{target_language_short_name}Subs-auto.srt"
                )
            )
            gst.output_file = output_srt_file
            # gst.model_name = "gemini-3.5-flash"
            gst.batch_size = 50
            gst.context_size = 50
            gst.max_retries = 5
            gst.resume = True
            gst.start_line = (
                progress[1] if progress and progress[1] == 1 else None
            )
            gst.thinking_level = "low"
            gst.streaming = False
            gst.skip_upgrade = True
            gst.description = build_description(Path(input_srt_file).parent)

            output_path = Path(output_srt_file)
            vtt_path = output_path.with_suffix(".vtt")
            update_partial_vtt = (
                bool(progress)
                and output_path.is_file()
                and vtt_path.is_file()
                and vtt_path.read_text(encoding="utf-8")
                == _srt_to_vtt_content(output_path.read_text(encoding="utf-8"))
            )
            if not progress and clean_rolling_srt(input_srt_file):
                log.info("🧹 Odstranjeni ponovljeni (drseči) napisi.")

            try:
                gst.translate()
            except Exception as translate_error:
                log.warning(f"⚠️ Napaka pri prevajanju: {translate_error}")
                if retry > 0:
                    log.info(f"🔄 Poskus povnovnega prevajanja ({retry}/3)...")
                    os.chmod(input_srt_file, 0o600)
                    return translate(
                        input_srt_file,
                        target_language,
                        target_language_short_name,
                        target_language_long_name,
                        retry=retry - 1,
                    )
                else:
                    raise

            convert_srt_to_vtt(output_srt_file, overwrite=update_partial_vtt)
            os.rename(
                input_srt_file,
                str(
                    str(
                        (
                            Path(input_srt_file).parent
                            / f"subtitles-{detected_lang}Subs.srt"
                        )
                    )
                ),
            )
            log.info(f"✅ Prevod zaključen: {output_srt_file}")

        return {
            "input_language": detected_lang,
            "input_file": input_srt_file,
            "output_language": target_language,
            "output_file": output_srt_file,
        }

    except Exception as e:
        log.error(f"❌ Napaka pri prevajanju {input_srt_file}: {e}")
        return None
