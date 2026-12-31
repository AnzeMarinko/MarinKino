"""Opt-in website account policy. Never migrate during request handling."""

import os
import re
import uuid
from pathlib import Path

from security_storage import atomic_write_json, locked_path, read_json


def enabled():
    return os.getenv("RODOVNIK_ENABLED") == "1"


def identity(restricted=True, *, rodovnik=True):
    return {
        "site_id": uuid.uuid4().hex,
        "grants": {"additional": not restricted, "rodovnik": rodovnik},
    }


def validate(users):
    seen = set()
    for row in users.values():
        uid = row.get("site_id", "")
        if (
            not re.fullmatch("[a-f0-9]{32}", uid)
            or uid in seen
            or type(row.get("grants", {}).get("rodovnik", True)) is not bool
            or type(row.get("grants", {}).get("additional")) is not bool
        ):
            raise ValueError("Invalid website account migration")
        seen.add(uid)


def migrate(path):
    with locked_path(path):
        users = read_json(path, None)
        if not users:
            raise ValueError("Missing account store")
        for row in users.values():
            if "site_id" not in row:
                if "grants" in row:
                    raise ValueError("Incomplete migration")
                row.update(identity(False))
        validate(users)
        atomic_write_json(path, users)


INACTIVE_CLOSURES = {"review", "uncertain", "failed"}


def closing(row):
    state = row.get("closure", {}).get("state")
    return bool(state and state not in INACTIVE_CLOSURES)


def blocked(row):
    return row.get("suspended") or row.get("closure", {}).get("state") in {
        "starting",
        "expiring",
        "cancelling",
    }


def additional(row):
    return (
        not blocked(row)
        and not row.get("closure", {}).get("deadline")
        and row.get("grants", {}).get("additional", True) is True
    )


def genealogy_grant(row):
    # Before per-account controls, the global audience covered every account.
    return row.get("grants", {}).get("rodovnik", True) is True


def invitation(row):
    """Describe assigned services without changing access."""
    kino = additional(row)
    trees = enabled() and genealogy_grant(row)
    if trees and kino:
        return {
            "brand": "anzemarinko.si",
            "title": "Povabilo v Rodovnik in MarinKino",
            "intro": (
                "Z enim računom lahko raziskuješ družinsko drevo v Rodovniku "
                "in odkrivaš filme ter glasbo v MarinKinu."
            ),
        }
    if trees:
        return {
            "brand": "Rodovnik",
            "title": "Povabilo v Rodovnik",
            "intro": (
                "Ustvari in raziskuj svoje družinsko drevo. Začni z imeni, "
                "ki jih poznaš, dodaj družinske fotografije in povabi "
                "sorodnike k sodelovanju."
            ),
        }
    if kino:
        return {
            "brand": "MarinKino",
            "title": "Povabilo v MarinKino",
            "intro": "Odkrij filme, glasbo in zgodbe za vso družino.",
        }
    return {
        "brand": "anzemarinko.si",
        "title": "Povabilo na anzemarinko.si",
        "intro": "Nastavi geslo za svoj račun anzemarinko.si.",
    }


def trial_member(row, state):
    uid = row.get("site_id")
    return bool(uid and uid == state.get("trial_uid") and genealogy_grant(row))


def in_audience(row, state):
    return state["open"] or trial_member(row, state)


def genealogy_access(row, opened):
    return not blocked(row) and (
        bool(row.get("is_admin")) or (opened and genealogy_grant(row))
    )


def reserved(path, name):
    return name.casefold() in metadata(path).get("reserved_names", [])


def reserve_name(path, name):
    # Called under the account lock, before removing a legacy username.
    state = metadata(path)
    state["reserved_names"] = sorted(
        set(state.get("reserved_names", [])) | {name.casefold()}
    )
    atomic_write_json(state_path(path), state)


def destination(target, row, opened):
    if re.fullmatch(r"/account/email/confirm/[A-Za-z0-9_-]{43}", target or ""):
        return target
    if genealogy_access(row, opened):
        if re.fullmatch(
            r"/rodovnik/[A-Za-z0-9_/-]*(?:\?[a-zA-Z0-9_=&-]*)?(?:#[\w-]+)?",
            target or "",
        ):
            return target
        if not additional(row):
            return "/rodovnik/"
    return "/" if additional(row) else "/blog"


def state_path(users_file):
    return Path(users_file).with_name("rodovnik-state.json")


def metadata(path):
    return read_json(
        state_path(path),
        {
            "open": False,
            "opened": False,
            "restricted_since": None,
            "version": 0,
        },
    )


def change_access(path, users, open_site, now):
    state = metadata(path)
    if state["open"] == open_site:
        return
    version = state["version"] + 1
    if open_site and not state["opened"]:
        state["launch"] = [row["site_id"] for row in users.values()]
    if open_site and state["restricted_since"] is not None:
        state.setdefault("closures", []).append(
            [state["restricted_since"], now, version]
        )
    state.update(
        open=open_site,
        opened=state["opened"] or open_site,
        version=version,
        restricted_since=None if open_site else now,
    )
    atomic_write_json(state_path(path), state)


def profile(name, row):
    return dict(
        uid=row["site_id"],
        name=name,
        admin=bool(row.get("is_admin")),
        active=not blocked(row) and not row.get("must_set_password", False),
        additional=additional(row),
        suspended=bool(row.get("suspended")),
        rodovnik=genealogy_grant(row),
        grant=row.get("grants", {}).get("additional", True),
        deadline=row.get("closure", {}).get("deadline"),
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--offline-account-store", type=Path, required=True)
    migrate(parser.parse_args().offline_account_store)
