"""Access-specific New Year newsletter shared by preview and delivery."""

import site_access

CAMPAIGN = "new-year-2027"
EDITIONS = {
    "both": "Rodovnik in MarinKino",
    "tree": "Rodovnik",
    "kino": "MarinKino",
    "site": "Samo skupne vsebine",
}


def rollout():
    if not site_access.enabled():
        return None
    from utils import users_file

    return site_access.metadata(users_file)


def edition(row, state):
    if (
        site_access.blocked(row)
        or site_access.closing(row)
        or row.get("must_set_password")
        or row.get("closure", {}).get("deadline")
    ):
        return None
    trees = state is not None and site_access.genealogy_access(
        row, site_access.in_audience(row, state)
    )
    if site_access.additional(row):
        return "both" if trees else "kino"
    return "tree" if trees else "site"


def content(version, origin):
    trees = version in ("both", "tree")
    kino = version in ("both", "kino")
    subject = (
        "Rodovnik na anzemarinko.si · Novičke in voščilo za 2027"
        if trees
        else "Novičke z anzemarinko.si in voščilo za 2027"
    )
    intro = (
        "Prejšnje povabilo v Rodovnik sem poslal jaz, Anže. Opravičujem se, "
        "če je bilo na prvi pogled videti kot zlonamerna pošta. "
        "Če želiš, lahko v brskalnik sam vpišeš anzemarinko.si "
        "in po prijavi izbereš Rodovnik."
        if trees
        else "Ob koncu leta ti pošiljam kratek pregled strani anzemarinko.si."
    )
    features = []
    if trees:
        features.append(
            (
                "Rodovnik",
                "Veš, kje sta se poročila tvoja stara starša? Začni pri sebi, "
                "dodaj sorodnike, fotografije in zgodbe. Raziskuj "
                "matične knjige, "
                "shrani vire in povabi domače k sodelovanju. "
                "Drevo je sprva zasebno. "
                "Obstoječe drevo lahko tudi uvoziš, primerjaš z drugim "
                "ali natisneš.",
                "/rodovnik/",
            )
        )
    if kino:
        features.extend(
            [
                (
                    "MarinKino",
                    "Oglej si film s slovenskimi podnapisi ali risanko, "
                    "poslušaj glasbo in Otroški radio, pobrskaj "
                    "med šalami ali pošlji predlog.",
                    "/",
                ),
                (
                    "Zdravje",
                    "Spremljaj vadbo, meritve in cilje. V nastavitvah "
                    "lahko prilagodiš tudi nočno temo in čas za odklop.",
                    "/health",
                ),
            ]
        )
    features.extend(
        [
            (
                "Blog Sončnice",
                "Preberi razmišljanja o življenju in hvaležnosti.",
                "/blog",
            ),
            ("Vreme", "Preveri napoved za svoj kraj.", "/weather"),
            (
                "Pod krinko",
                "Zaigrajte besedno igro na enem telefonu.",
                "/pod_krinko",
            ),
        ]
    )
    wish = (
        "Tebi in tvojim najdražjim želim obilo blagoslova, zdravja "
        "in miru v novem letu 2027!"
    )
    links = [(name, text, origin + path) for name, text, path in features]
    meme = (
        origin + "/newsletter_image/file/2026_januar/meme.jpg"
        if kino
        else None
    )
    text = "\n\n".join(
        [
            "Živjo!",
            intro,
            *(f"{name}: {detail}\n{url}" for name, detail, url in links),
            *([f"Še nekaj za nasmeh: {meme}"] if meme else []),
            wish,
            "Anže Marinko",
        ]
    )
    return dict(
        subject=subject,
        intro=intro,
        features=links,
        wish=wish,
        meme=meme,
        trees=trees,
        kino=kino,
        text=text,
    )


def validate_delivery(check, addresses):
    """Do not deliver stale private content after a grant or address change."""
    from security_storage import locked_path
    from utils import users, users_file

    with locked_path(users_file):
        row = users.get(check["name"])
        if (
            not row
            or row.get("site_id") != check["uid"]
            or row.get("emails") != addresses
            or edition(row, rollout()) != check["edition"]
            or (check["test"] and not row.get("is_admin"))
        ):
            raise ValueError("Newsletter recipient or permissions changed")
