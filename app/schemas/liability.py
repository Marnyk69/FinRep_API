from datetime import date, datetime
from typing import Annotated, ClassVar
from pydantic import Field
from app.schemas.common import Amount, CurrencyCode, NonNegative, Schema


class LiabilityUpdate(Schema):
    non_negative_input: ClassVar[frozenset] = frozenset({"interest_rate", "monthly_payment"})

    title: str | None = None
    liability_type_id: int | None = None
    institution_id: int | None = None
    currency_code: CurrencyCode | None = None
    principal_amount: Annotated[Amount, Field(gt=0)] | None = None
    interest_rate: Amount | None = None
    monthly_payment: Amount | None = None
    start_date: date | None = None
    maturity_date: date | None = None
    fixation_end_date: date | None = None
    collateral_asset_id: int | None = None
    note: str | None = None


class LiabilityCreate(LiabilityUpdate):
    title: str
    liability_type_id: int
    currency_code: CurrencyCode
    principal_amount: Annotated[Amount, Field(gt=0)]


class LiabilityResponse(LiabilityCreate):
    id: int
    advisor_id: int
    created_at: datetime


class LiabilityBalanceUpdate(Schema):
    balance_date: date | None = None
    balance: NonNegative | None = None
    source: str | None = None


class LiabilityBalanceCreate(LiabilityBalanceUpdate):
    balance_date: date
    balance: NonNegative


class LiabilityBalanceResponse(LiabilityBalanceCreate):
    id: int
    liability_id: int
    created_at: datetime
