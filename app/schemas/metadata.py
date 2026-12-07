from datetime import datetime
from typing import Literal
from pydantic import Field
from app.schemas.common import Schema


class DictionaryUpdate(Schema):
    code: str | None = None
    name: str | None = None
    sort_order: int | None = None


class DictionaryCreate(DictionaryUpdate):
    code: str
    name: str


class DictionaryResponse(DictionaryCreate):
    id: int
    created_at: datetime


FlowDirection = Literal["deposit", "withdrawal", "final_withdrawal", "income", "none"]


class FlowTypeUpdate(DictionaryUpdate):
    direction: FlowDirection | None = None


class FlowTypeCreate(DictionaryCreate):
    direction: FlowDirection


class FlowTypeResponse(FlowTypeCreate):
    id: int
    created_at: datetime


class RegionUpdate(DictionaryUpdate):
    code: str | None = Field(default=None, max_length=50)


class RegionCreate(DictionaryCreate):
    code: str = Field(max_length=50)


class RegionResponse(RegionCreate):
    id: int
    created_at: datetime


class ProductClassUpdate(RegionUpdate):
    pass


class ProductClassCreate(RegionCreate):
    pass


class ProductClassResponse(RegionResponse):
    pass


class ProductSubclassUpdate(DictionaryUpdate):
    product_class_id: int | None = None
    index_series: str | None = None


class ProductSubclassCreate(DictionaryCreate):
    product_class_id: int
    index_series: str | None = None


class ProductSubclassResponse(ProductSubclassCreate):
    id: int
    created_at: datetime


class AssetSubclassUpdate(DictionaryUpdate):
    asset_class_id: int | None = None
    is_investment: bool | None = None


class AssetSubclassCreate(DictionaryCreate):
    asset_class_id: int
    is_investment: bool = True


class AssetSubclassResponse(AssetSubclassCreate):
    id: int
    created_at: datetime


class AccountTypeUpdate(Schema):
    name: str | None = None
    is_tax_advantaged: bool | None = None


class AccountTypeCreate(AccountTypeUpdate):
    name: str
    is_tax_advantaged: bool = False


class AccountTypeResponse(AccountTypeCreate):
    id: int
    created_at: datetime
