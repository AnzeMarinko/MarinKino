import logging
import os
import pathlib
import secrets
import smtplib
import ssl
from datetime import date
from email.headerregistry import Address
from email.message import EmailMessage
from typing import List

import redis
from flask import session
from flask_login import UserMixin
from redis.exceptions import RedisError
from werkzeug.security import generate_password_hash

from blog_subscribers import normalize_subscribers
from profile_icons import assign_missing_profile_choices
from security_http import guest_identity
from security_storage import (
    atomic_write_json,
    locked_path,
    read_json,
    safe_resolved_path,
)

log = logging.getLogger(__name__)
redis_client = redis.Redis(
    host=os.getenv("REDIS_HOST", "localhost"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
    health_check_interval=30,
)


def get_guest_identity() -> str:
    return guest_identity()


SUBSCRIBERS_FILE = os.path.join(
    os.path.dirname(__file__), "..", "data", "blog_subscribers.json"
)


def load_blog_subscribers() -> List[dict[str, str]]:
    return normalize_subscribers(read_json(SUBSCRIBERS_FILE, []))


def save_blog_subscribers(subscribers: List[dict[str, str] | str]):
    atomic_write_json(SUBSCRIBERS_FILE, normalize_subscribers(subscribers))


def safe_path(base_folder, filename):
    return safe_resolved_path(base_folder, filename)


FLASK_ENV = os.getenv("FLASK_ENV", "development")

# Load users
users_file = (
    "data/users.json" if FLASK_ENV == "production" else "data/test_users.json"
)
with locked_path(users_file):
    users = read_json(users_file, None)
    needs_save = users is None
    if users is None:
        password = secrets.token_urlsafe(24)
        users = {
            "admin": {
                "is_admin": True,
                "must_change_password": True,
                "password_hash": generate_password_hash(password),
                "emails": [os.getenv("GMAIL_USERNAME")],
                "incoming_date": date.today().isoformat(),
            }
        }
        # One-time local bootstrap credential; never stored in the user JSON.
        bootstrap = pathlib.Path(users_file).with_name(
            ".initial-admin-password"
        )
        descriptor = os.open(
            bootstrap,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(descriptor, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(password + "\n")
    for entry in users.values():
        if "initial_password" in entry:
            entry.pop("initial_password")
            needs_save = True
        if assign_missing_profile_choices(entry):
            needs_save = True
    if needs_save:
        atomic_write_json(users_file, users)


class User(UserMixin):
    def __init__(self, username):
        self.id = username
        self.is_admin = users.get(username, {}).get("is_admin", False)
        self.emails = users.get(username, {}).get("emails", [])
        self.usage_lock = users.get(username, {}).get("usage_lock")
        self.must_change_password = users.get(username, {}).get(
            "must_change_password", False
        )


def is_current_admin_view(user):
    return (
        user.is_authenticated
        and user.is_admin
        and session.get("view_as", None) != "anonymous"
        and session.get("view_as", None) not in {"user", "restricted"}
    )


def find_user_by_email(email, users_dict):
    if not email:
        return None
    for username, data in users_dict.items():
        for aux_email in data.get("emails") or []:
            if (
                isinstance(aux_email, str)
                and aux_email.lower() == email.lower()
            ):
                return username
    return None


def send_mail(
    to,
    cc=None,
    bcc=None,
    subject="",
    text="",
    html="",
    batch_id="",
    blog=False,
    rodovnik=False,
    illustration=False,
    invitation_brand=None,
):
    """Send email using Gmail SMTP"""
    msg = EmailMessage()

    account_mail = batch_id in {
        "site_news_2027",
        "new_user_setup",
        "reset_password",
        "email_change",
        "email_change_notice",
    }
    if blog:
        sender = "Rože dobrega"
    elif rodovnik:
        sender = "Rodovnik"
    elif batch_id == "new_user_setup" and invitation_brand in {
        "Rodovnik",
        "MarinKino",
    }:
        sender = invitation_brand
    else:
        sender = "anzemarinko.si" if account_mail else "MarinKino"
    if sender != "anzemarinko.si":
        sender += " (anzemarinko.si)"
    msg["From"] = Address(sender, addr_spec=os.environ["MAIL_SENDER"])
    msg["To"] = ", ".join(to) if isinstance(to, list) else to

    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)

    msg["Subject"] = subject

    msg.set_content(text)

    if html:
        msg.add_alternative(html, subtype="html")
        if illustration and (rodovnik or invitation_brand == "Rodovnik"):
            msg.get_payload()[-1].add_related(
                pathlib.Path(__file__).with_name("lipa.png").read_bytes(),
                maintype="image",
                subtype="png",
                cid="<lipa>",
                disposition="inline",
            )

    recipients = []
    for field in (to, cc, bcc):
        if field:
            recipients += field if isinstance(field, list) else [field]

    base = f"mail:{date.today().isoformat()[:7]}:{batch_id}"
    try:
        redis_client.sadd(f"{base}:recipients", *recipients)
    except RedisError:
        log.warning("Mail statistics unavailable")
    context = ssl.create_default_context()

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
            server.starttls(context=context)
            server.login(os.getenv("GMAIL_USERNAME"), os.getenv("GMAIL_TOKEN"))

            failed = server.send_message(msg, to_addrs=recipients)

            try:
                for email in recipients:
                    if email in (failed or {}):
                        code, reason = failed[email]
                        redis_client.hset(
                            f"{base}:errors",
                            find_user_by_email(email, dict(users)) or email,
                            f"{code} {reason}",
                        )
            except RedisError:
                # Delivery outcome is authoritative; optional counters cannot
                # turn an accepted/partial send into a retryable failure.
                log.warning("Mail statistics unavailable")

    except smtplib.SMTPException as e:
        try:
            redis_client.hset(
                f"{base}:errors",
                f"smtp_exception_{date.today().isoformat()}",
                str(e),
            )
        except RedisError:
            log.warning("Mail statistics unavailable")
        raise

    return failed or {}
