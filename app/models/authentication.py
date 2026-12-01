from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, SmallInteger, Text, text
from app.core.database import Base


class UserCredential(Base):
    __tablename__ = "user_credentials"
    __table_args__ = {"schema": "public"}

    user_id = Column(BigInteger, ForeignKey("public.users.id", ondelete="CASCADE"), primary_key=True)
    password_hash = Column(Text, nullable=False)
    password_changed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    failed_attempts = Column(SmallInteger, nullable=False, server_default=text("0"))
    locked_until = Column(DateTime(timezone=True))
    last_login_at = Column(DateTime(timezone=True))
    totp_secret_encrypted = Column(Text)
    totp_enabled_at = Column(DateTime(timezone=True))
    totp_last_step = Column(BigInteger)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("public.users.id", ondelete="CASCADE"), nullable=False)
    token_hash = Column(Text, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

