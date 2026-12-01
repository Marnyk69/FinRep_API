import pyotp
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core import auth
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core import ratelimit
from app.core.ratelimit import limit_login_attempts
from app.core.security import hash_password, verify_password
from app.models.authentication import UserCredential, UserSession
from app.models.user import User
from app.schemas.auth import (
    MeResponse, PasswordChangeRequest, PasswordRequest, TokenResponse, TotpRequest, TotpSetupResponse,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


def no_store(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


TWO_FACTOR_REQUIRED = "Two-factor code required"


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(limit_login_attempts)])
def login(
    request: Request,
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    totp_code: str | None = Form(default=None, max_length=64),
    db: Session = Depends(get_db),
):
    # E-mail is matched case-insensitively; NUL cannot be sent to PostgreSQL.
    email = form_data.username.strip().lower()
    password = form_data.password
    # One address may fail only a few times on one account (existing or not),
    # so a single source cannot lock somebody else's account.
    source = (ratelimit.client_address(request), email[:320])
    ratelimit.check_account_failures(*source)
    try:
        token = authenticate(db, email, password, totp_code)
    except HTTPException as exc:
        # A correct password without the second factor is not a failed attempt.
        if exc.status_code == 401 and exc.detail != TWO_FACTOR_REQUIRED:
            ratelimit.record_account_failure(*source)
        raise
    ratelimit.clear_account_failures(*source)
    no_store(response)
    return token


def authenticate(db, email, password, totp_code):
    if not email or len(email) > 320 or len(password) > 1024 or "\x00" in email + password:
        verify_password("x", auth.DUMMY_PASSWORD_HASH)
        raise auth.unauthorized()
    user = db.execute(
        text("SELECT * FROM public.app_login_user(:email)"),
        {"email": email},
    ).mappings().first()
    if user is None or not user["is_active"]:
        verify_password(password, auth.DUMMY_PASSWORD_HASH)
        raise auth.unauthorized()

    credentials = auth.locked_credentials(db, user["id"])
    auth.check_password(db, credentials, password)
    if credentials.totp_enabled_at is not None:
        if not totp_code:
            raise auth.unauthorized(TWO_FACTOR_REQUIRED)
        auth.consume_totp(db, credentials, totp_code)

    auth.reset_failures(credentials)
    credentials.last_login_at = func.clock_timestamp()
    auth.purge_sessions(db, user["id"])
    token = auth.issue_session(db, user["id"])
    db.commit()
    return token


@router.get("/me", response_model=MeResponse)
def me(response: Response, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Who is logged in: what the frontend needs to show the right screens."""
    totp_enabled_at = db.query(UserCredential.totp_enabled_at).filter(
        UserCredential.user_id == user.id
    ).scalar()
    no_store(response)
    return {
        "id": user.id, "email": user.email, "is_admin": user.is_admin,
        "totp_enabled": totp_enabled_at is not None,
        "session_expires_at": db.info["session_expires_at"],
    }


@router.post("/logout", status_code=204)
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.query(UserSession).filter(
        UserSession.id == db.info["session_id"], UserSession.user_id == user.id
    ).update({"revoked_at": func.clock_timestamp()}, synchronize_session=False)
    db.commit()


@router.post("/password", response_model=TokenResponse)
def change_password(
    data: PasswordChangeRequest, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    credentials = auth.locked_credentials(db, user.id, check_session=True)
    auth.check_password(db, credentials, data.current_password.get_secret_value())
    new_password = data.new_password.get_secret_value()
    if "\x00" in new_password:
        raise HTTPException(422, "Password contains an unsupported character")
    if new_password == data.current_password.get_secret_value():
        raise HTTPException(422, "New password must differ from the current one")
    if credentials.totp_enabled_at is not None:
        if not data.code:
            raise auth.unauthorized(TWO_FACTOR_REQUIRED)
        auth.consume_totp(db, credentials, data.code)
    credentials.password_hash = hash_password(new_password)
    auth.reset_failures(credentials)
    # The DB trigger sets password_changed_at and revokes every existing session.
    db.flush()
    auth.purge_sessions(db, user.id)
    token = auth.issue_session(db, user.id)
    db.commit()
    no_store(response)
    return token


@router.post("/totp/setup", response_model=TotpSetupResponse)
def setup_totp(
    data: PasswordRequest, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    credentials = auth.locked_credentials(db, user.id, check_session=True)
    auth.check_password(db, credentials, data.password.get_secret_value())
    if credentials.totp_enabled_at is not None:
        raise HTTPException(409, "Two-factor authentication is already enabled")
    secret = pyotp.random_base32()
    credentials.totp_secret_encrypted = auth.TOTP_CIPHER.encrypt(secret.encode("ascii")).decode("ascii")
    credentials.totp_last_step = None
    # Do not clear failures here: setup must not bypass the code-attempt limit.
    db.commit()
    no_store(response)
    return {
        "secret": secret,
        "provisioning_uri": pyotp.TOTP(secret).provisioning_uri(
            name=user.email, issuer_name=auth.TOTP_ISSUER
        ),
    }


@router.post("/totp/enable", response_model=TokenResponse)
def enable_totp(
    data: TotpRequest, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    credentials = auth.locked_credentials(db, user.id, check_session=True)
    auth.check_password(db, credentials, data.password.get_secret_value())
    if credentials.totp_enabled_at is not None:
        raise HTTPException(409, "Two-factor authentication is already enabled")
    if credentials.totp_secret_encrypted is None:
        raise HTTPException(409, "Set up two-factor authentication first")
    auth.consume_totp(db, credentials, data.code)
    credentials.totp_enabled_at = func.clock_timestamp()
    auth.reset_failures(credentials)
    # The DB trigger revokes existing sessions before the new one is inserted.
    db.flush()
    token = auth.issue_session(db, user.id)
    db.commit()
    no_store(response)
    return token


@router.post("/totp/disable", response_model=TokenResponse)
def disable_totp(
    data: TotpRequest, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    credentials = auth.locked_credentials(db, user.id, check_session=True)
    auth.check_password(db, credentials, data.password.get_secret_value())
    if credentials.totp_enabled_at is None:
        raise HTTPException(409, "Two-factor authentication is not enabled")
    auth.consume_totp(db, credentials, data.code)
    credentials.totp_enabled_at = None
    credentials.totp_secret_encrypted = None
    credentials.totp_last_step = None
    auth.reset_failures(credentials)
    db.flush()
    token = auth.issue_session(db, user.id)
    db.commit()
    no_store(response)
    return token

