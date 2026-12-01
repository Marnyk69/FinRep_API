from datetime import date, datetime
from typing import Annotated
from pydantic import Field
from app.schemas.common import Amount, CurrencyCode, Schema


class CurrencyCreate(Schema):
    code: CurrencyCode
    name: str
    minor_unit: int = Field(default=2, ge=-32768, le=32767)


class CurrencyUpdate(Schema):
    name: str | None = None
    minor_unit: Annotated[int, Field(ge=-32768, le=32767)] | None = None


class CurrencyResponse(CurrencyCreate):
    created_at: datetime


class ExchangeRateRequest(Schema):
    rate: Annotated[Amount, Field(gt=0)]
    source: str | None = Field(default=None, max_length=50)


class ExchangeRateResponse(ExchangeRateRequest):
    currency_code: CurrencyCode
    rate_date: date
    created_at: datetime

