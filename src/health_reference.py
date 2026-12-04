"""Local screening references; no profile is sent to external services.

Sources: CDC adult BMI categories (20+), NICE NG246 waist/height guidance.
These are population screening bands, not personalized treatment targets.
"""

BMI_BANDS = (
    ("Pod referenčnim razponom", 16, 18.5),
    ("Običajni referenčni razpon", 18.5, 25),
    ("Povišan ITM", 25, 30),
    ("Visok ITM", 30, 40),
)
WAIST_BANDS = (
    ("Običajno razmerje", 0.4, 0.5),
    ("Povečano razmerje", 0.5, 0.6),
    ("Visoko razmerje", 0.6, 0.7),
)


def reference_ranges(profile, today):
    height = profile.get("height_cm")
    birth = profile.get("birth_month")
    months = (
        (today.year - int(birth[:4])) * 12 + today.month - int(birth[5:])
        if birth
        else None
    )
    result = {
        "age_years": months // 12 if months is not None else None,
        "adult": months is not None and months >= 240,
        "bmi_bands": [],
        "waist_bands": [],
        "waist_limit_cm": None,
        "bmi_rules": BMI_BANDS,
        "waist_rules": WAIST_BANDS,
    }
    if not height or not result["adult"]:
        return result
    square = (height / 100) ** 2
    result["bmi_bands"] = [
        {
            "label": label,
            "low_kg": round(low * square, 1),
            "high_kg": round(high * square, 1),
            "bmi_low": low,
            "bmi_high": high,
        }
        for label, low, high in BMI_BANDS
    ]
    result["waist_limit_cm"] = round(height * 0.5, 1)
    result["waist_bands"] = [
        {
            "label": label,
            "low_cm": round(height * low, 1),
            "high_cm": round(height * high, 1),
            "ratio_low": low,
            "ratio_high": high,
        }
        for label, low, high in WAIST_BANDS
    ]
    return result
