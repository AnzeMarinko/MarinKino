"""Profile SVG paths and palette adapted from Rodovnik tree emblems."""

import secrets

ICONS = {
    "person": (
        "Oseba",
        "M17 7a5 5 0 1 1-10 0 5 5 0 1 1 10 0M3 22a9 8 0 0 1 18 0",
    ),
    "child": (
        "Otrok",
        "M21 13a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 4q-3 5 2 4M9 12h.2M15 12h.2M9 16q3 3 6 0",
    ),
    "hiker": (
        "Pohodnik",
        "M15 4a2 2 0 1 1-4 0 2 2 0 1 1 4 0M5 22l5-8 2-6 4 4h4M10 14l5 3v5M19 9v13M8 7l-2 6",
    ),
    "graduate": ("Diplomant", "M1 7l11-5 11 5-11 5ZM5 9v6q7 6 14 0V9M22 8v11"),
    "car": (
        "Avto",
        "M3 11l3-7h12l3 7v8H3ZM3 11h18M6 15h2m8 0h2M5 19v2m14-2v2",
    ),
    "bike": (
        "Kolo",
        "M9 16a4 4 0 1 1-8 0 4 4 0 1 1 8 0M23 16a4 4 0 1 1-8 0 4 4 0 1 1 8 0M5 16l4-8h7l-5 8H5M8 5l3 11M6 5h4M19 16l-4-13h4",
    ),
    "boat": ("Jadrnica", "M2 17h20l-4 5H6ZM12 17V2l9 12h-9M9 6v8H3Z"),
    "train": (
        "Vlak",
        "M5 3Q12 1 19 3v15H5ZM5 11h14M12 3v8M8 14h.2m7.8 0h.2M8 18l-4 4m12-4 4 4",
    ),
    "plane": (
        "Letalo",
        "M10 9V4q2-5 4 0v5l8 5v2l-8-2v4l3 3v1l-5-1-5 1v-1l3-3v-4l-8 2v-2Z",
    ),
    "bus": (
        "Avtobus",
        "M3 4h18v15H3ZM3 13h18M9 4v9m6-9v9M6 16h1m10 0h1M6 19v2m12-2v2",
    ),
    "family": (
        "Družina",
        "M9 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M21 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M1.5 20v-5q0-5 6-4M22.5 20v-5q0-5-6-4M14.4 13a2.4 2.4 0 1 1-4.8 0 2.4 2.4 0 1 1 4.8 0M8 21a4 4 0 0 1 8 0",
    ),
    "smile": (
        "Nasmešek",
        "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM7 9h1m8 0h1M7 14q5 7 10 0",
    ),
    "horse": (
        "Konj",
        "M5 22v-8l4-7V2l5 3 3 1 4 8-4 3-5-5-2 5v5M9 7l5 2m1 1h1",
    ),
    "bull": (
        "Bik",
        "M6 8Q1 8 2 2l6 4m10 2q5 0 4-6l-6 4M6 8l2 12 4 2 4-2 2-12-6-3ZM8 11h1m6 0h1M10 18h4",
    ),
    "deer": (
        "Jelen",
        "M8 10 5 5V1m0 4L1 3m7 4V3m8 7 3-5V1m0 4 4-2m-7 4V3M7 11l5-3 5 3-2 9-3 2-3-2Z",
    ),
    "bear": (
        "Medved",
        "M5 9C-2 6 5-2 9 5Q12 4 15 5C19-2 26 6 19 9C27 26-3 26 5 9ZM9 11h.2M15 11h.2M9 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M11 15h2l-1 1Z",
    ),
    "wolf": (
        "Volk",
        "M3 2l6 5 3-1 3 1 6-5-1 9 2 4-4 1-6 6-6-6-4-1 2-4ZM7 11l2 2m8-2-2 2M10 17h4l-2 2Z",
    ),
    "fox": (
        "Lisica",
        "M3 3 10 7h4l7-4-2 11-7 8-7-8ZM3 3l4 10 5 9 5-9 4-10 M7 12h2m6 0h2M11 18h2",
    ),
    "cat": (
        "Mačka",
        "M4 12V3l6 4h4l6-4v9q3 10-8 10T4 12ZM7 13h2m6 0h2m-6 4h2M1 17l6 1m10 0 6-1",
    ),
    "rabbit": (
        "Zajec",
        "M8 12C0 0 9-3 11 10M13 10c2-13 11-10 3 2M18 16a6 6 0 1 1-12 0 6 6 0 0 1 12 0ZM9 15h1m4 0h1m-4 4h2",
    ),
    "owl": (
        "Sova",
        "M4 9V2l6 4h4l6-4v7c4 13-20 13-16 0Z M10 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M20 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z m10 13 2 3 2-3M8 20v2m8-2v2M7 10h.1m10 0h.1",
    ),
    "bird": ("Ptica", "M3 14q0-9 10-5 0-9 7-5l3 3-4 2q3 13-13 12l-4 2 2-6Z"),
    "dove": ("Golob", "M2 12q5 1 7-5l1-5q6 2 6 7l3-1 3 3-4 2q-1 9-12 8l3-4Z"),
    "stork": (
        "Štorklja",
        "M22 5l-6-3q-4-1-4 4v5Q6 10 2 16q15 4 14-6V6ZM6 14l5-1M10 17v5m4-6v6M15 4h.1",
    ),
    "fish": (
        "Riba",
        "M17 8q-8-10-15 4 7 14 15 4l5 4V4ZM6 11h.1M9 7l4-4 2 5m-6 9 4 4 2-5",
    ),
    "turtle": (
        "Želva",
        "M3 15a8 8 0 0 1 16 0ZM3 15l-2-2M18 11q5-6 5 0 0 3-4 3"
        "M5 15v4h3l1-4m4 0 1 4h3v-4M7 15l2-5h4l2 5M9 10 7 8m6 2 2-2",
    ),
    "dog": (
        "Pes",
        "M7 5q5-3 10 0l4 1 2 8-4 1-3-7M7 5 3 6l-2 8 4 1 3-7"
        "M5 15q0 7 7 7t7-7M9 12h.2M15 12h.2M10 15h4l-2 2Z"
        "M12 17q-2 3-4 1m4-1q2 3 4 1",
    ),
    "butterfly": (
        "Metulj",
        "M12 8C1-6-2 15 10 13C0 24 12 25 12 15c0 10 12 9 2-2C26 15 23-6 12 8ZM12 7v11m0-11L9 3m3 4 3-4",
    ),
    "bee": (
        "Čebela",
        "M12 8C1-3-2 12 9 12m3-4c11-11 14 4 3 4 M17 14c0 9-10 9-10 0s10-9 10 0ZM8 12h8M7 16h10M9 20h6 m-5-13-2-3m6 3 2-3M12 22v1",
    ),
    "tree": ("Drevo", "M12 22v-8M8 22h8M12 2 5 10h3l-5 7h18l-5-7h3Z"),
    "oak": (
        "Hrast",
        "M9 22h6M10 22v-7m4 7v-7M8 15c-7 2-8-7-3-8-1-6 7-7 8-3 5-4 10 1 7 5 5 3 0 9-6 6M10 17l-3-4m7 4 3-4",
    ),
    "leaf": (
        "List",
        "M3 21C-2 2 15 5 21 2c1 16-6 20-18 19ZM3 21 17 7M7 17v-6m4 2h6",
    ),
    "acorn": (
        "Želod",
        "M12 5V2M5 12V9c0-6 14-6 14 0v3ZM6 12c0 6 3 8 6 10 3-2 6-4 6-10M4 12h16M8 8l2 2m4-2 2 2",
    ),
    "flower": (
        "Roža",
        "M12 9C5 0 2 10 9 12C0 18 10 23 12 15C16 24 24 16 15 12C24 7 15 0 12 9ZM10 12h4M12 10v4",
    ),
    "mushroom": (
        "Goba",
        "M2 13c0-14 20-14 20 0ZM9 13l-1 8h8l-1-8M7 8h.1M12 5h.1M17 9h.1",
    ),
    "wheat": (
        "Žitni klas",
        "M12 22V9q-5-4 0-8 5 4 0 8ZM12 14Q5 14 5 7q7 1 7 7M12 14q7 0 7-7-7 1-7 7M12 20q-7 0-7-6 6 0 7 6M12 20q7 0 7-6-6 0-7 6",
    ),
    "grapes": (
        "Grozd",
        "M12 5V2m0 3q4-5 8-2l-4 3M9 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M15 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M21 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M12 14a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M18 14a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z M15 20a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    ),
    "pear": (
        "Hruška",
        "M12 3V1m0 4c-4-3-5 1-5 4 0 3-5 4-5 8 0 7 20 7 20 0 0-4-5-5-5-8 0-3-1-7-5-4ZM12 3q3-3 6-1",
    ),
    "cherries": (
        "Češnji",
        "M10 17a4 4 0 1 1-8 0 4 4 0 1 1 8 0M22 17a4 4 0 1 1-8 0 4 4 0 1 1 8 0M6 14Q13 10 14 2q-1 6 4 12M14 3Q7 0 3 6q6 3 11-3Z",
    ),
    "clover": (
        "Štiriperesna deteljica",
        "M11 11C1 14 0 6 5 6 5 1 13 1 11 11ZM13 11C10 1 18 0 18 5 23 5 23 13 13 11ZM13 13C23 10 24 18 19 18 19 23 11 23 13 13ZM11 13C14 23 6 24 6 19 1 19 1 11 11 13ZM12 12 3 22",
    ),
    "mountain": ("Gora", "m1 22 9-19 5 10 3-6 5 15ZM7 10l3 2 3-2"),
    "waves": (
        "Valovi",
        "M2 6q3-4 7 0t7 0 7 0M2 12q3-4 7 0t7 0 7 0M2 18q3-4 7 0t7 0 7 0",
    ),
    "sun": (
        "Sonce",
        "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
    ),
    "star": ("Zvezda", "m12 2 3 6 7 1-5 5 1 8-6-4-6 4 1-8-5-5 7-1Z"),
    "stars": (
        "Zvezdice",
        "m9 2 2 6 6 2-6 2-2 6-2-6-6-2 6-2ZM19 15l1 3 3 1-3 1-1 3-1-3-3-1 3-1Z",
    ),
    "heart": ("Srce", "M12 21 3 12C-3 3 8-2 12 6c4-8 15-3 9 6Z"),
    "book": (
        "Knjiga",
        "M12 5C8 2 4 2 2 3v17c3-1 6-1 10 2 4-3 7-3 10-2V3c-2-1-6-1-10 2Z M12 5v17M5 7l4 1m-4 3 4 1m6-4 4-1m-4 5 4-1",
    ),
    "crown": ("Krona", "M5 17 2 6l6 5 4-8 4 8 6-5-3 11ZM5 21h14"),
    "house": ("Hiša", "m2 11 10-9 10 9M5 9v13h14V9M10 22v-8h4v8"),
    "hayrack": (
        "Kozolec",
        "M1 8l4-5h14l4 5ZM4 8v14M12 8v14M20 8v14M3 11h18M3 14h18M3 17h18M3 20h18",
    ),
    "church": (
        "Cerkev",
        "M12 1v5M10 3h4M8 16V10l4-4 4 4v6M2 15l6-3m8 0 6 3M3 15v7h18v-7M10 22v-4a2 2 0 0 1 4 0v4M12 11v2",
    ),
    "castle": (
        "Grad",
        "M3 22V4h3v3h3V4h6v3h3V4h3v18ZM9 22v-6a3 3 0 0 1 6 0v6M7 11h1m8 0h1",
    ),
    "bridge": (
        "Most",
        "M2 7h20M3 7v10h2a7 7 0 0 1 14 0h2V7M3 4v3m6-3v3m6-3v3m6-3v3M2 21q2.5-2 5 0t5 0 5 0 5 0",
    ),
    "horseshoe": (
        "Podkev",
        "M4 3h5C3 23 21 23 15 3h5C29 28-5 28 4 3ZM5.5 7h.2M5 12h.2M7 17h.2M18.5 7h-.2M19 12h-.2M17 17h-.2M12 19h.1",
    ),
    "anchor": (
        "Sidro",
        "M15 5a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM12 8v14M7 11h10 M2 13v4l3-1M22 13v4l-3-1M2 17c3 7 17 7 20 0",
    ),
    "key": (
        "Ključ",
        "M16 14a6 6 0 1 0-6-6L2 16v6h5v-3h3v-3h4zM18 6a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 1 1 2.4 0",
    ),
    "shield": (
        "Družinski grb",
        "M12 2q4 3 9 3v6q0 7-9 11-9-4-9-11V5q5 0 9-3ZM12 2v20M3 11h18",
    ),
    "quill": (
        "Pisateljsko pero",
        "M2 22 17 7M6 18Q5 10 13 5Q17 2 22 2L20 9l-5 2h4q-5 7-13 7Z",
    ),
    "spiral": ("Spirala", "M12 12c-4-4-8 4-2 6 9 3 14-10 5-14C2-2-5 18 7 22"),
    "diamonds": (
        "Rombi",
        "m12 2 5 5-5 5-5-5Zm0 10 5 5-5 5-5-5ZM2 12l3-3 3 3-3 3Zm14 0 3-3 3 3-3 3Z",
    ),
}

COLORS = {
    "wine": ("Vinsko rdeča", "#932a4a"),
    "red": ("Rdeča", "#b94b45"),
    "coral": ("Koralna", "#d45942"),
    "orange": ("Oranžna", "#b66a24"),
    "gold": ("Zlata", "#96751b"),
    "olive": ("Olivna", "#6b762a"),
    "forest": ("Gozdno zelena", "#154637"),
    "green": ("Zelena", "#32745b"),
    "mint": ("Metina", "#249879"),
    "teal": ("Turkizna", "#237d83"),
    "sky": ("Nebesno modra", "#1989b5"),
    "blue": ("Modra", "#326da8"),
    "navy": ("Mornarsko modra", "#203968"),
    "indigo": ("Indigo", "#5058a5"),
    "purple": ("Vijolična", "#8257a3"),
    "plum": ("Slivova", "#923c82"),
    "pink": ("Rožnata", "#be527e"),
    "brown": ("Rjava", "#805b43"),
    "slate": ("Siva", "#596575"),
    "charcoal": ("Antracitna", "#30343d"),
}


def assign_missing_profile_choices(user):
    """Randomize missing choices once, preserving each valid selection."""
    changed = False
    for field, options in (("profile_icon", ICONS), ("profile_color", COLORS)):
        if user.get(field) not in options:
            user[field] = secrets.choice(tuple(options))
            changed = True
    return changed
