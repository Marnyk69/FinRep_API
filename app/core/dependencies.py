from datetime import datetime, timedelta, timezone

from fastapi import Depends, Response
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.auth import (
    SESSION_MINUTES, TOKEN_PATTERN, active_session_query, extend_session, token_hash, unauthorized,
)
from app.core.database import get_db, set_advisor_id
from app.models.authentication import UserSession
from app.models.user import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

# Tells the frontend when the session ends (it moves while the user works).
EXPIRES_HEADER = "X-Session-Expires-At"


def get_current_user(
    response: Response, token: str = Depends(oauth2_scheme), db: Session = Depends(get_db),
):
    if TOKEN_PATTERN.fullmatch(token) is None:
        raise unauthorized()
    session = active_session_query(db).filter(
        UserSession.token_hash == token_hash(token)
    ).first()
    if session is None:
        raise unauthorized()
    session_id, user_id, expires_at = session.id, session.user_id, session.expires_at

    # Sliding expiration: a request in the second half of the idle time moves
    # the end forward (at most once per half an hour, so it costs no write otherwise).
    if expires_at - datetime.now(timezone.utc) < timedelta(minutes=SESSION_MINUTES / 2):
        expires_at = extend_session(db, session_id) or expires_at

    # The session lookup already began a transaction with no advisor context.
    set_advisor_id(db, user_id)
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if user is None:
        raise unauthorized()
    db.info["session_id"] = session_id
    db.info["is_admin"] = user.is_admin
    db.info["session_expires_at"] = expires_at
    response.headers[EXPIRES_HEADER] = expires_at.isoformat()
    return user
