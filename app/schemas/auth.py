from datetime import datetime
from typing import Literal

from pydantic import Field, SecretStr
from app.schemas.common import Schema


class TokenResponse(Schema):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime


class PasswordRequest(Schema):
    password: SecretStr = Field(min_length=1, max_length=1024)


class PasswordChangeRequest(Schema):
    current_password: SecretStr = Field(min_length=1, max_length=1024)
    new_password: SecretStr = Field(min_length=12, max_length=1024)
    # Required only when two-factor authentication is enabled.
    code: str | None = Field(default=None, min_length=1, max_length=64)


class TotpRequest(PasswordRequest):
    code: str = Field(min_length=1, max_length=64)


class TotpSetupResponse(Schema):
    secret: str
    provisioning_uri: str


class MeResponse(Schema):
    id: int
    email: str
    is_admin: bool
    totp_enabled: bool
    session_expires_at: datetime
