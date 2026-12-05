"""Odstranjevanje "drsečih" podnapisov v stilu YouTube (vsaka vrstica se pojavi dvakrat)."""

import os
import re
import tempfile
from pathlib import Path

import pysrt

_TAG_RE = re.compile(r"<[^>]+>")
MIN_ROLLING_RATIO = 0.3
MAX_DURATION_MS = 10 * 1000  # 10 sekund
MERGE_THRESHOLD_MS = 1000  # 1 sekunda


def _norm(line):
    return " ".join(_TAG_RE.sub("", line).split())


def _cue_lines(sub):
    return [ln for ln in (_norm(x) for x in sub.text.splitlines()) if ln]


def _ends_with_terminal_punctuation(text):
    """Preveri ali se tekst konča s terminalno ločilom."""
    if not text.strip():
        return False
    # Vzemi zadnje znake in preveri
    last_char = text.rstrip()[-1] if text.rstrip() else ""
    return last_char in ".!?)>]"


def is_rolling(subs):
    """Vsaj ~30 % napisov se začne z vrstico, ki je bila prej na zaslonu."""
    pairs = repeated = 0
    prev = []
    for sub in subs:
        lines = _cue_lines(sub)
        if prev and lines:
            pairs += 1
            if lines[0] in prev:
                repeated += 1
        prev = lines
    return pairs >= 5 and repeated / pairs >= MIN_ROLLING_RATIO


def dedupe_rolling(subs):
    """Vsaka vrstica ostane enkrat, od prvega pojava do zadnjega izginotja."""
    entries = []  # [start, end, text]
    prev_entries = {}
    for sub in subs:
        current = {}
        for line in _cue_lines(sub):
            entry = prev_entries.get(line)
            if entry is not None:
                entry[1] = sub.end
            else:
                entry = [sub.start, sub.end, line]
                entries.append(entry)
            current[line] = entry
        prev_entries = current

    result = pysrt.SubRipFile()
    for entry in entries:
        # vrstice, ki se začnejo ob istem času, združimo v en napis
        if result and result[-1].start == entry[0]:
            result[-1].text += "\n" + entry[2]
            if entry[1] > result[-1].end:
                result[-1].end = entry[1]
            continue
        result.append(
            pysrt.SubRipItem(start=entry[0], end=entry[1], text=entry[2])
        )

    for cur, nxt in zip(result, result[1:]):
        if cur.end > nxt.start:
            cur.end = nxt.start
    result.clean_indexes()
    return result


def _merge_short_subs(subs):
    """Merge podnapise, ki ne končajo s terminalno ločilo in so blizu naslednjega."""
    if len(subs) < 2:
        return subs

    result = pysrt.SubRipFile()
    i = 0

    while i < len(subs):
        current = pysrt.SubRipItem(
            start=subs[i].start, end=subs[i].end, text=subs[i].text
        )

        # Preveri ali bi se dal merge z naslednjim
        if i + 1 < len(subs):
            next_sub = subs[i + 1]
            gap_ms = next_sub.start.ordinal - current.end.ordinal

            last_line = (
                current.text.strip().splitlines()[-1] if current.text else ""
            )
            should_merge = (
                not _ends_with_terminal_punctuation(last_line)
                and gap_ms < MERGE_THRESHOLD_MS
                and gap_ms >= 0
            )

            if should_merge:
                # Merge: uporabi skupne čase
                current.text = current.text + "\n" + next_sub.text
                current.end = next_sub.end
                i += 2  # Preskoči naslednji podnapis
                result.append(current)
                continue

        result.append(current)
        i += 1

    result.clean_indexes()
    return result


def _enforce_min_duration(subs):
    """Podaljšaj podnapise, ki trajajo manj kot MIN_DURATION_MS."""
    MIN_DURATION_MS = 1000  # 1 sekunda
    for sub in subs:
        duration_ms = sub.end.ordinal - sub.start.ordinal
        if duration_ms < MIN_DURATION_MS:
            sub.end = pysrt.SubRipTime(
                milliseconds=sub.start.ordinal + MIN_DURATION_MS
            )
    return subs


def _enforce_max_duration(subs):
    """Skrajšaj podnapise, ki trajajo več kot MAX_DURATION_MS."""
    for sub in subs:
        duration_ms = sub.end.ordinal - sub.start.ordinal
        if duration_ms > MAX_DURATION_MS:
            sub.end = pysrt.SubRipTime(
                milliseconds=sub.start.ordinal + MAX_DURATION_MS
            )
    return subs


def _srt_to_vtt_content(srt_content):
    """Pretvori SRT vsebino v VTT format."""
    lines = (
        srt_content.replace("\r\n", "\n")
        .replace("\r", "\n")
        .splitlines(keepends=True)
    )
    converted = "WEBVTT\n\n" + "".join(
        line.replace(",", ".") if "-->" in line else line for line in lines
    )
    return converted


def clean_rolling_srt(srt_path):
    """Če so napisi drseči, prepiše SRT datoteko in posodobi VTT. Vrne True ob popravku."""
    subs = pysrt.open(srt_path, encoding="utf-8")
    if not is_rolling(subs):
        return False

    cleaned_subs = dedupe_rolling(subs)
    cleaned_subs = _enforce_max_duration(cleaned_subs)
    cleaned_subs = _merge_short_subs(cleaned_subs)
    cleaned_subs = _enforce_min_duration(cleaned_subs)
    cleaned_subs.save(srt_path, encoding="utf-8")

    # Posodobi VTT datoteko, če obstaja
    vtt_path = Path(srt_path).with_suffix(".vtt")
    if vtt_path.exists():
        srt_content = Path(srt_path).read_text(encoding="utf-8")
        vtt_content = _srt_to_vtt_content(srt_content)

        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{vtt_path.name}.", suffix=".tmp", dir=vtt_path.parent
        )
        try:
            with os.fdopen(
                descriptor, "w", encoding="utf-8", newline=""
            ) as file:
                os.fchmod(
                    file.fileno(),
                    vtt_path.stat().st_mode & 0o777
                    if vtt_path.exists()
                    else 0o644,
                )
                file.write(vtt_content)
            os.replace(temporary, vtt_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    return True
