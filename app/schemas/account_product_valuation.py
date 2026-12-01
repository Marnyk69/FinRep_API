from datetime import date, datetime
from typing import ClassVar
from pydantic import Field
from app.schemas.common import Amount, BulkDeleteRequest, CurrencyCode, Schema


class AccountProductValuationCreate(Schema):
    non_negative_input: ClassVar[frozenset] = frozenset({"value"})

    currency_code: CurrencyCode
    valuation_date: date
    value: Amount
    source: str | None = Field(default=None, max_length=100)


class AccountProductValuationUpdate(Schema):
    non_negative_input: ClassVar[frozenset] = frozenset({"value"})

    currency_code: CurrencyCode | None = None
    valuation_date: date | None = None
    value: Amount | None = None
    source: str | None = Field(default=None, max_length=100)


class AccountProductValuationResponse(AccountProductValuationCreate):
    id: int
    account_product_id: int
    created_at: datetime

