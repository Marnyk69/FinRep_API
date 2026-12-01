from datetime import date, datetime
from app.schemas.common import CurrencyCode, NonNegative, Schema


class AssetValuationCreate(Schema):
    currency_code: CurrencyCode
    valuation_date: date
    value: NonNegative
    source: str | None = None


class AssetValuationUpdate(Schema):
    currency_code: CurrencyCode | None = None
    valuation_date: date | None = None
    value: NonNegative | None = None
    source: str | None = None


class AssetValuationResponse(AssetValuationCreate):
    id: int
    asset_id: int
    created_at: datetime
