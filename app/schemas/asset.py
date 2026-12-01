from datetime import date, datetime
from typing import ClassVar
from pydantic import Field
from app.schemas.common import Amount, CurrencyCode, Schema


class AssetUpdate(Schema):
    non_negative_input: ClassVar[frozenset] = frozenset({"purchase_value"})

    currency_code: CurrencyCode | None = None
    title: str | None = Field(default=None, max_length=100)
    purchase_value: Amount | None = None
    purchase_date: date | None = None
    asset_subclass_id: int | None = None
    is_managed: bool | None = None
    note: str | None = None


class AssetCreate(AssetUpdate):
    currency_code: CurrencyCode
    title: str = Field(max_length=100)
    purchase_value: Amount
    asset_subclass_id: int


class AssetResponse(AssetCreate):
    id: int
    advisor_id: int
    created_at: datetime
