import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import parseaddr

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import database
from .domain import uid

bp = Blueprint("auth", __name__)
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32))
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def valid_email(value):
    return len(value) <= 254 and bool(EMAIL.fullmatch(value))

def issue_token(db, user, purpose, hours):
    token = secrets.token_urlsafe(36)
    db.run("DELETE FROM tokens WHERE uid=? AND (purpose=? OR expires<?)", (user, purpose, int(time.time())))
    db.run("INSERT INTO tokens VALUES(?,?,?,?)", (digest(token), user, int(time.time()) + hours * 3600, purpose))
    return token

def consume_rate(db, label, maximum, seconds):
    stamp = int(time.time())
    key = digest(label)
    row = db.one("INSERT INTO attempts(key,hits,expires) VALUES(?,1,?) "
                 "ON CONFLICT(key) DO UPDATE SET hits=CASE WHEN attempts.expires<? THEN 1 ELSE attempts.hits+1 END, "
                 "expires=CASE WHEN attempts.expires<? THEN excluded.expires ELSE attempts.expires END RETURNING hits",
                 (key, stamp + seconds, stamp, stamp))
    if secrets.randbelow(100) == 0:
        db.run("DELETE FROM attempts WHERE expires<?", (stamp,))
    return row["hits"] <= maximum

def smtp_ready():
    return bool(os.getenv("SMTP_HOST") and (os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER")))

def send_link(recipient, token, subject="Your Cedar Winds sign-in link"):
    base = os.getenv("PORTAL_PUBLIC_URL") or os.getenv("APP_URL") or request.url_root
    link = base.rstrip("/") + "/access/" + token
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER")
    message["To"] = recipient
    message.set_content("Open this link to set your Cedar Winds Portal password:\n\n" + link)
    with smtp_connection() as server:
        server.send_message(message)

def open_smtp(host, port, secure):
    context = ssl.create_default_context()
    server = (smtplib.SMTP_SSL(host, port, timeout=5, context=context)
              if secure else smtplib.SMTP(host, port, timeout=5))
    try:
        if not secure:
            server.starttls(context=context)
        username = os.getenv("SMTP_USER", "").strip()
        if username:
            server.login(username, os.getenv("SMTP_PASSWORD", ""))
    except BaseException:
        server.close()
        raise
    return server

def smtp_connection():
    host = os.environ["SMTP_HOST"].strip()
    configured = os.getenv("SMTP_SECURE", "").strip().lower()
    port = int(os.getenv("SMTP_PORT", "").strip() or ("465" if configured in {"true", "1"} else "587"))
    secure = configured in {"true", "1"} if configured else port == 465
    candidates = [(port, secure)]
    if port in {465, 587}:
        candidates.extend(item for item in ((port, port == 465), (465, True), (587, False))
                          if item not in candidates)
    logger = logging.getLogger(__name__)
    for index, (candidate_port, implicit) in enumerate(candidates):
        try:
            return open_smtp(host, candidate_port, implicit)
        except smtplib.SMTPAuthenticationError:
            raise
        except (OSError, smtplib.SMTPException) as error:
            logger.warning("SMTP connection on port %s (%s) failed: %s",
                           candidate_port, "TLS" if implicit else "STARTTLS", type(error).__name__)
            if index == len(candidates) - 1:
                raise

def log_smtp_failure(logger, error):
    logger.warning(
        "Portal SMTP failed: %s (SMTP code %s, network errno %s)",
        type(error).__name__, getattr(error, "smtp_code", "-"), getattr(error, "errno", "-"),
    )

def check_configured_smtp(logger):
    run = os.getenv("CEDAR_SMTP_CHECK")
    if not run:
        return
    with database(write=True) as db:
        claim = db.one("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT DO NOTHING RETURNING key",
                       ("smtp_check:" + digest(run), "started"))
    if not claim:
        return
    if not smtp_ready():
        logger.warning("Portal SMTP check: no host or sender configured")
        return
    try:
        with smtp_connection() as server:
            sender = parseaddr(os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER"))[1]
            recipient = os.getenv("OWNER_EMAIL", "").strip().lower()
            if not valid_email(sender) or not valid_email(recipient):
                logger.warning("Portal SMTP check: sender or owner address is invalid")
                return
            mail_status, _ = server.mail(sender)
            recipient_status = None
            if 200 <= mail_status < 300:
                recipient_status, _ = server.rcpt(recipient)
            server.rset()
        logger.warning("Portal SMTP check: sender status %s, recipient status %s", mail_status, recipient_status)
    except (smtplib.SMTPException, OSError, ValueError) as error:
        log_smtp_failure(logger, error)

def seed_owner():
    email = os.getenv("OWNER_EMAIL", "").strip().lower()
    if not valid_email(email):
        return
    first = os.getenv("OWNER_FIRST_NAME", "Cedar Winds")
    last = os.getenv("OWNER_LAST_NAME", "")
    password = os.getenv("CEDAR_OWNER_PASSWORD")
    with database(write=True) as db:
        existing = db.one("SELECT id FROM users WHERE email=?", (email,))
        if not existing:
            db.run("INSERT INTO users (id,email,name,role,password) VALUES(?,?,?,?,?) ON CONFLICT(email) DO NOTHING",
                   (uid(), email, f"{first} {last}".strip(), "owner",
                    generate_password_hash(password) if password else None))

@bp.get("/login")
def login():
    return render_template("login.html")

@bp.post("/login")
def authenticate():
    email = request.form.get("email", "").strip().lower()[:254]
    password = request.form.get("password", "")[:256]
    with database(write=True) as db:
        ok = consume_rate(db, "login-ip:" + (request.remote_addr or ""), 35, 900)
        if ok:
            ok = consume_rate(db, "login-email:" + email, 12, 900)
        user = db.one("SELECT * FROM users WHERE email=? AND disabled=0", (email,)) if ok else None
    if ok and check_password_hash((user or {}).get("password") or DUMMY_HASH, password) and user and user["password"]:
        target=session.get("record_after_login")
        session.clear()
        session["uid"] = user["id"]
        session["auth"] = digest(user["password"])
        return redirect(url_for("detail",**target) if target else url_for("portfolio"))
    flash("Sign-in failed. Check your details or request an access link.", "error")
    return render_template("login.html"), 401

@bp.post("/access")
def access():
    email = request.form.get("email", "").strip().lower()[:254]
    token = None
    with database(write=True) as db:
        ip_ok = consume_rate(db, "access-ip:" + (request.remote_addr or ""), 18, 3600)
        address_ok = ip_ok and consume_rate(db, "access-email:" + email, 4, 3600)
        if address_ok and smtp_ready():
            user = db.one("SELECT * FROM users WHERE email=? AND disabled=0", (email,))
            if user:
                token = issue_token(db, user["id"], "reset", 2)
    if token:
        try:
            send_link(email, token)
        except (smtplib.SMTPException, OSError, ValueError) as error:
            log_smtp_failure(g.app_logger, error)
    flash("If this address has access, Cedar Winds will send a password setup link.", "success")
    return redirect(url_for("auth.login"))

@bp.route("/access/<token>", methods=["GET", "POST"])
def setup(token):
    if len(token) > 90:
        abort(404)
    key = digest(token)
    with database() as db:
        record = db.one("SELECT t.*, u.name FROM tokens t JOIN users u ON t.uid=u.id "
                        "WHERE digest=? AND expires>? AND u.disabled=0", (key, int(time.time())))
    if not record:
        abort(404)
    if request.method == "GET":
        return render_template("setup.html", record=record)
    password = request.form.get("password", "")
    if not 12 <= len(password) <= 256:
        flash("Use a password between 12 and 256 characters.", "error")
        return render_template("setup.html", record=record), 400
    password_hash = generate_password_hash(password)
    with database(write=True) as db:
        claimed = db.one("DELETE FROM tokens WHERE digest=? AND expires>? RETURNING uid", (key, int(time.time())))
        if not claimed:
            abort(404)
        db.run("UPDATE users SET password=? WHERE id=? AND disabled=0", (password_hash, claimed["uid"]))
        db.run("DELETE FROM tokens WHERE uid=?", (claimed["uid"],))
    session.clear()
    session["uid"] = claimed["uid"]
    session["auth"] = digest(password_hash)
    return redirect(url_for("portfolio"))

@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))

def verify_csrf():
    token = session.get("csrf")
    if not token or not hmac.compare_digest(token, request.form.get("_csrf", "")):
        abort(400, "Your form expired. Reload the page and try again.")


def owner_recovery_config():
    link_hash = os.getenv("CEDAR_OWNER_RECOVERY_HASH", "")
    owner = os.getenv("OWNER_EMAIL", "").strip().lower()
    try:
        expires = int(os.getenv("CEDAR_OWNER_RECOVERY_EXPIRES", "0"))
    except ValueError:
        expires = 0
    if len(link_hash) != 64 or not valid_email(owner) or expires <= int(time.time()):
        abort(404)
    return link_hash, owner

@bp.route("/owner-setup", methods=["GET", "POST"])
def owner_setup():
    link_hash, email = owner_recovery_config()
    marker = "owner_recovery:" + link_hash
    if request.method == "GET":
        with database() as db:
            if db.one("SELECT key FROM settings WHERE key=?", (marker,)):
                abort(404)
        return render_template("owner_setup.html")
    code, password = request.form.get("code", "").strip(), request.form.get("password", "")
    with database(write=True) as db:
        allowed = consume_rate(db, "owner-recovery:" + (request.remote_addr or ""), 12, 900)
    if not allowed:
        abort(429)
    if len(code) > 100 or not hmac.compare_digest(digest(code), link_hash):
        flash("That setup code is invalid or expired.", "error")
        return render_template("owner_setup.html"), 400
    if not 12 <= len(password) <= 256:
        flash("Use a password between 12 and 256 characters.", "error")
        return render_template("owner_setup.html"), 400
    password_hash = generate_password_hash(password)
    with database(write=True) as db:
        account = db.one("SELECT id FROM users WHERE email=? AND role='owner' AND disabled=0", (email,))
        if not account:
            abort(404)
        claimed = db.one("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT DO NOTHING RETURNING key",
                         (marker, "used"))
        if not claimed:
            abort(404)
        db.run("UPDATE users SET password=? WHERE id=?", (password_hash, account["id"]))
        db.run("DELETE FROM tokens WHERE uid=?", (account["id"],))
    session.clear()
    session["uid"] = account["id"]
    session["auth"] = digest(password_hash)
    return redirect(url_for("portfolio"))
