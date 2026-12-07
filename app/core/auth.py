import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from fastapi import HTTPException
from sqlalchemy import func, text

from app.core.database import SessionLocal
from app.core.security import hash_password, verify_password
from app.models.authentication import UserCredential, UserSession

load_dotenv()

# Idle timeout and maximum session length.
SESSION_MINUTES = 60
SESSION_MAX_HOURS = 12
# Account lockout.
MAX_FAILED_ATTEMPTS = 20
PASSWORD_FAILURE_POINTS = 1
TOTP_FAILURE_POINTS = 4
LOCKOUT_MINUTES = 15
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
TOTP_ISSUER = os.getenv("TOTP_ISSUER", "Financial Advisor")
try:
    TOTP_CIPHER = Fernet(os.environ["TOTP_ENCRYPTION_KEY"])
except (KeyError, ValueError) as exc:
    raise RuntimeError("Set TOTP_ENCRYPTION_KEY to a persistent Fernet key") from exc

DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def utc_now():
    return datetime.now(timezone.utc)


def unauthorized(detail="Invalid credentials"):
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def token_hash(token):
    return sha256(token.encode("utf-8")).hexdigest()


def active_session_query(db):
    return db.query(UserSession).join(
        UserCredential, UserCredential.user_id == UserSession.user_id
    ).filter(
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > func.clock_timestamp(),
        UserSession.created_at >= UserCredential.password_changed_at,
    )


def token_is_active(token):
    """Quick token check before a large request body is read."""
    if not token or TOKEN_PATTERN.fullmatch(token) is None:
        return False
    with SessionLocal() as db:
        return active_session_query(db).filter(
            UserSession.token_hash == token_hash(token)
        ).first() is not None


def extend_session(db, session_id):
    """Extend the session; returns the new expiry."""
    expires_at = db.execute(text("""
        UPDATE public.user_sessions
        SET expires_at = LEAST(clock_timestamp() + make_interval(mins => :minutes),
                               created_at + make_interval(hours => :max_hours))
        WHERE id = :session_id
          AND LEAST(clock_timestamp() + make_interval(mins => :minutes),
                    created_at + make_interval(hours => :max_hours)) > expires_at
        RETURNING expires_at
    """), {"session_id": session_id, "minutes": SESSION_MINUTES, "max_hours": SESSION_MAX_HOURS}).scalar()
    if expires_at is not None:
        db.commit()
    return expires_at


def issue_session(db, user_id):
    token = secrets.token_urlsafe(32)
    expires_at = utc_now() + timedelta(minutes=SESSION_MINUTES)
    db.add(UserSession(
        user_id=user_id, token_hash=token_hash(token), expires_at=expires_at,
        created_at=func.clock_timestamp(),
    ))
    return {"access_token": token, "token_type": "bearer", "expires_at": expires_at}


def purge_sessions(db, user_id):
    db.query(UserSession).filter(
        UserSession.user_id == user_id,
        (UserSession.expires_at < func.clock_timestamp()) | UserSession.revoked_at.isnot(None),
    ).delete(synchronize_session=False)


def locked_credentials(db, user_id, check_session=False):
    credentials = db.query(UserCredential).filter(
        UserCredential.user_id == user_id
    ).populate_existing().with_for_update().first()
    if credentials is None:
        raise unauthorized()
    if check_session:
        current = active_session_query(db).filter(
            UserSession.id == db.info["session_id"], UserSession.user_id == user_id
        ).first()
        if current is None:
            raise unauthorized()
    if credentials.locked_until is not None:
        if credentials.locked_until > utc_now():
            verify_password("x", DUMMY_PASSWORD_HASH)
            raise unauthorized()
        credentials.failed_attempts = 0
        credentials.locked_until = None
    return credentials


def fail_authentication(db, credentials, points=PASSWORD_FAILURE_POINTS):
    credentials.failed_attempts = min(credentials.failed_attempts + points, MAX_FAILED_ATTEMPTS)
    if credentials.failed_attempts >= MAX_FAILED_ATTEMPTS:
        credentials.locked_until = utc_now() + timedelta(minutes=LOCKOUT_MINUTES)
    db.commit()
    raise unauthorized()


def check_password(db, credentials, password):
    try:
        valid = verify_password(password, credentials.password_hash)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        fail_authentication(db, credentials)


def reset_failures(credentials):
    credentials.failed_attempts = 0
    credentials.locked_until = None


def decrypt_totp_secret(credentials):
    try:
        return TOTP_CIPHER.decrypt(credentials.totp_secret_encrypted.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError, AttributeError, UnicodeError):
        raise HTTPException(503, "Two-factor verification is unavailable")


def consume_totp(db, credentials, code):
    secret = decrypt_totp_secret(credentials)
    matched_step = None
    if code is not None and re.fullmatch(r"[0-9]{6}", code):
        totp = pyotp.TOTP(secret)
        current_step = int(utc_now().timestamp()) // totp.interval
        for step in range(current_step - 1, current_step + 2):
            if credentials.totp_last_step is not None and step <= credentials.totp_last_step:
                continue
            if totp.verify(code, for_time=step * totp.interval):
                matched_step = step
                break
    if matched_step is None:
        fail_authentication(db, credentials, TOTP_FAILURE_POINTS)
    credentials.totp_last_step = matched_step

