"""Free Google website links for public blog content only."""

import re
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

from blog_i18n import normalize_language


def requested_translation_language(parameters, cookies):
    """Use explicit translation signals, never browser language or IP."""
    cookie = re.fullmatch(
        r"/(?:auto|[a-z]{2,3})/([a-z]{2,3}(?:-[a-z]{2,4})?)",
        unquote(cookies.get("googtrans", "")),
        flags=re.IGNORECASE,
    )
    for candidate in (
        parameters.get("_x_tr_tl"),
        parameters.get("lang"),
        cookie.group(1) if cookie else None,
    ):
        if not isinstance(candidate, str) or not re.fullmatch(
            r"[a-z]{2,3}(?:-[a-z]{2,4})?", candidate, flags=re.IGNORECASE
        ):
            continue
        code = candidate.lower()
        if code.split("-")[0] == "sl":
            return "sl"
        canonical = normalize_language(code)
        return canonical if canonical != "sl" else code
    return "unknown"


def translate_url(source_url, language):
    """Strip arbitrary query data and carry only the validated language."""
    language = normalize_language(language)
    parsed = urlsplit(source_url)
    source_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, "", "")
    )
    if language == "sl":
        return source_url
    source_url += "?" + urlencode({"lang": language})
    query = urlencode({"sl": "sl", "tl": language, "u": source_url})
    return f"https://translate.google.com/translate?{query}"
