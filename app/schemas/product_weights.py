from datetime import date, datetime
from typing import Annotated
from pydantic import Field
from app.schemas.common import Amount, CurrencyCode, Schema


class ProductWeightRequest(Schema):
    weight: Annotated[Amount, Field(ge=0, le=1)]


class ProductWeightResponse(ProductWeightRequest):
    product_id: int
    as_of_date: date
    created_at: datetime


class ProductSubclassWeightResponse(ProductWeightResponse):
    product_subclass_id: int


class ProductRegionWeightResponse(ProductWeightResponse):
    region_id: int


class ProductCurrencyWeightResponse(ProductWeightResponse):
    currency_code: CurrencyCode
