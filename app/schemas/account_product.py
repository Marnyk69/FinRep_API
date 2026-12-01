from datetime import date, datetime
from typing import Annotated
from pydantic import Field
from app.schemas.common import CurrencyCode, NonNegative, Schema


class AccountProductUpdate(Schema):
    product_id: int | None = None
    currency_code: CurrencyCode | None = None
    bucket_id: int | None = None
    is_in_portfolio: bool | None = None
    is_managed: bool | None = None
    is_in_decumulation: bool | None = None
    is_secured: bool | None = None
    valuation_method: str | None = None
    start_date: date | None = None
    takeover_date: date | None = None
    takeover_value: NonNegative | None = None
    end_date: date | None = None
    one_time_investment: NonNegative | None = None
    regular_investment: NonNegative | None = None
    payments_per_year: Annotated[int, Field(gt=0, le=32767)] | None = None
    entry_fee: NonNegative | None = None
    note: str | None = None


class AccountProductCreate(AccountProductUpdate):
    product_id: int
    currency_code: CurrencyCode
    is_in_portfolio: bool = True
    is_managed: bool = True
    is_in_decumulation: bool = False
    is_secured: bool = False


class AccountProductResponse(AccountProductCreate):
    account_id: int
    id: int
    created_at: datetime
    updated_at: datetime

