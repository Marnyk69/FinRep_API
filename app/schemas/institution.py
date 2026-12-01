from datetime import datetime
from typing import Annotated
from pydantic import Field
from app.schemas.common import Schema

CountryCode = Annotated[str, Field(pattern="^[A-Z]{2}$")]


class InstitutionUpdate(Schema):
    name: str | None = None
    institution_type: str | None = None
    country_code: CountryCode | None = None


class InstitutionCreate(InstitutionUpdate):
    name: str


class InstitutionResponse(InstitutionCreate):
    id: int
    advisor_id: int | None
    created_at: datetime
