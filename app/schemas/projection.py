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
    source: str                       # where the series comes from and how its return is calculated
    licence: str
    first_month: date | None          # stored history (null = not downloaded yet)
    last_month: date | None
    months: int


class ExcludedPart(Schema):
    """Part of a product left out of the simulation."""
    product_id: int
    title: str
    subclass: str                     # "Class – Subclass", or "Nezařazeno" for missing weights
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
    portfolio_value: Amount           # all products of the client
    start_value: Amount               # the simulated part
    covered_share: Amount             # start_value / portfolio_value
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
    month_index: int                  # 0 = starting value
    value_date: date
    p10: Amount
    p50: Amount
    p90: Amount


class ProjectionResponse(Schema):
    # null = the outlook has not been calculated yet
    info: ProjectionInfoResponse | None
    # True = the portfolio, the proposed split or the index returns changed
    # after the calculation and the recalculation did not succeed (see detail)
    stale: bool
    # Why the outlook is missing or stale: the worker's reason (no index
    # returns, no portfolio ...) or that the worker is not available.
    detail: str | None = None
    current: list[ProjectionPointResponse]
    target: list[ProjectionPointResponse]
