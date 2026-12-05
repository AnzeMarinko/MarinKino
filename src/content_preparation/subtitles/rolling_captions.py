"""Odstranjevanje "drsečih" podnapisov v stilu YouTube (vsaka vrstica se pojavi dvakrat)."""

import re

import pysrt

_TAG_RE = re.compile(r"<[^>]+>")
MIN_ROLLING_RATIO = 0.3


def _norm(line):
    return " ".join(_TAG_RE.sub("", line).split())


def _cue_lines(sub):
    return [ln for ln in (_norm(x) for x in sub.text.splitlines()) if ln]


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


def clean_rolling_srt(srt_path):
    """Če so napisi drseči, prepiše datoteko v očiščeno obliko. Vrne True ob popravku."""
    subs = pysrt.open(srt_path, encoding="utf-8")
    if not is_rolling(subs):
        return False
    dedupe_rolling(subs).save(srt_path, encoding="utf-8")
    return True
