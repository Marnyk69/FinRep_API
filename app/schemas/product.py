from datetime import date, datetime
from typing import Annotated, Literal
from pydantic import Field
from app.schemas.common import Amount, CurrencyCode, NonNegative, Schema


class ProductUpdate(Schema):
    title: str | None = None
    product_class_id: int | None = None
    currency_code: CurrencyCode | None = None
    isin: Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")] | None = None
    ticker: str | None = None
    producer_id: int | None = None
    is_currency_hedged: bool | None = None
    strategy: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    risk_level: Annotated[int, Field(ge=1, le=7)] | None = None
    min_horizon_years: NonNegative | None = None
    lock_up_years: NonNegative | None = None
    liquidity_days: Annotated[int, Field(ge=0, le=32767)] | None = None
    min_investment: NonNegative | None = None
    distribution_frequency: Annotated[int, Field(ge=0, le=32767)] | None = None
    valuation_method: str | None = None
    entry_fee: NonNegative | None = None
    management_fee: NonNegative | None = None
    performance_fee: NonNegative | None = None
    performance_hurdle: Amount | None = None
    ter: NonNegative | None = None
    ms_category: str | None = None
    ms_star_rating: Annotated[int, Field(ge=1, le=5)] | None = None
    ms_medalist_rating: Literal["Gold", "Silver", "Bronze", "Neutral", "Negative"] | None = None
    ms_esg_globes: Annotated[int, Field(ge=1, le=5)] | None = None
    aum: NonNegative | None = None
    aum_date: date | None = None


class ProductCreate(ProductUpdate):
    title: str
    product_class_id: int
    currency_code: CurrencyCode
    is_currency_hedged: bool = False


class ProductResponse(ProductCreate):
    id: int
    advisor_id: int | None
    created_at: datetime
    updated_at: datetime

