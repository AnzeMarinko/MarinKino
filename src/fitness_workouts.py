"""Four activity suggestions and legacy journal field labels."""

STYLES = {
    "steady": "Umirjeno / enakomerno",
    "intervals": "Intervali",
    "distance": "Na razdaljo",
    "circuit": "Krožna vadba",
    "recovery": "Regeneracija",
}
EQUIPMENT = {
    "bodyweight": "Lastna teža",
    "kettlebell": "Kettlebell",
    "weights": "Uteži",
    "band": "Elastika",
    "other": "Drugo",
}
GENERAL_ADVICE = {
    "cycling": {
        "description": (
            "Kolesarjenje razvija vzdržljivost. Če kolesariš zunaj, izberi varno traso, "
            "uporabljaj čelado ter prilagodi tempo pripravljenosti."
        )
    },
    "running": {
        "description": (
            "Tek je aerobna dejavnost. Začni postopoma, izmenjuj tek "
            "in hojo ter povečuj obremenitev glede na počutje."
        )
    },
    "strength": {
        "description": (
            "Vadba z lastno težo in utežmi krepi mišice. "
            "Težo postopoma povečuj. Najprej osvoji tehniko; "
            "zabeleži skupno obremenitev, v opombo pa vaje, serije "
            "in ponovitve."
        ),
        "url": ["https://www.youtube.com/watch?v=_lDQBN32ZD4"],
    },
    "cardio": {
        "description": (
            "Kardio vključuje aerobne vaje, kot so korakanje, ples "
            "ali vadba v krogu. Izberi zahtevnost, pri kateri "
            "lahko varno vztrajaš."
        ),
        "url": [
            "https://www.youtube.com/watch?v=-hSma-BRzoo",
            "https://www.youtube.com/watch?v=FeR-4_Opt-g",
        ],
    },
}

# One suggestion per activity type; completed sessions form the journal.
SUGGESTIONS = (
    {"id": "cycling", "kind": "cycling", "title": "Kolesarjenje"},
    {"id": "running", "kind": "running", "title": "Tek"},
    {"id": "strength", "kind": "strength", "title": "Uteži"},
    {"id": "cardio", "kind": "cardio", "title": "Kardio"},
)
