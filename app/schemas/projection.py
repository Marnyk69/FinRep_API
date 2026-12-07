from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.schemas.common import Amount, CurrencyCode, Schema

Weight = Annotated[Decimal, Field(gt=0, le=1, allow_inf_nan=False)]
class SimWeight(Schema):
    product_subclass_id: int
    weight: Weight


class SimWeightResponse(Schema):
    client_id: int
    product_subclass_id: int
    product_subclass_code: str
    product_subclass_name: str
    product_class_name: str
    weight: Amount
    updated_at: datetime


class IndexSeriesResponse(Schema):
    code: str
    name: str
    currency_code: CurrencyCode
    source: str
    licence: str
    first_month: date | None
    last_month: date | None
    months: int


class ExcludedPart(Schema):
    """Part of a product left out of the simulation."""
    product_id: int
    title: str
    subclass: str
    value: Amount
    reason: Literal["no_series", "short_history"]


class MissingTer(Schema):
    product_id: int
    title: str


class ProjectionInfoResponse(Schema):
    advisor_id: int
    client_id: int
    client_name: str | None
    currency_code: CurrencyCode
    as_of_date: date
    portfolio_value: Amount
    start_value: Amount
    covered_share: Amount
    excluded: list[ExcludedPart]
    horizon_months: int
    simulations: int
    seed: int
    returns_from: date
    returns_to: date
    fee_current: Amount | None
    fee_target: Amount | None
    has_target: bool
    missing_ter: list[MissingTer] = []
    calculated_at: datetime


class ProjectionPointResponse(Schema):
    month_index: int
    value_date: date
    p10: Amount
    p50: Amount
    p90: Amount


class ProjectionResponse(Schema):
    info: ProjectionInfoResponse | None
    stale: bool
    detail: str | None = None
    current: list[ProjectionPointResponse]
    target: list[ProjectionPointResponse]
