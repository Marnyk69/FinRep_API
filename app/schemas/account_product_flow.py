from datetime import date, datetime
from pydantic import Field
from app.schemas.common import Amount, BulkDeleteRequest, CurrencyCode, Schema


class AccountProductFlowCreate(Schema):
    currency_code: CurrencyCode
    flow_type_id: int
    flow_date: date
    value: Amount
    source: str | None = Field(default=None, max_length=100)


class AccountProductFlowUpdate(Schema):
    id: int
    currency_code: CurrencyCode | None = None
    flow_type_id: int | None = None
    flow_date: date | None = None
    value: Amount | None = None
    source: str | None = Field(default=None, max_length=100)


class AccountProductFlowResponse(AccountProductFlowCreate):
    id: int
    account_product_id: int
    created_at: datetime

