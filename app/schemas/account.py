from datetime import date, datetime
from pydantic import Field
from app.schemas.common import CurrencyCode, Schema


class AccountCreate(Schema):
    account_number: str
    currency_code: CurrencyCode
    name: str | None = Field(default=None, max_length=100)
    institution_id: int | None = None
    account_type_id: int | None = None
    opened_at: date | None = None
    note: str | None = None


class AccountUpdate(Schema):
    account_number: str | None = None
    currency_code: CurrencyCode | None = None
    name: str | None = Field(default=None, max_length=100)
    institution_id: int | None = None
    account_type_id: int | None = None
    opened_at: date | None = None
    note: str | None = None


class AccountResponse(AccountCreate):
    id: int
    advisor_id: int
    created_at: datetime

