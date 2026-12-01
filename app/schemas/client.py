from datetime import date, datetime
from app.schemas.common import Schema


class ClientCreate(Schema):
    first_name: str
    last_name: str
    birth_date: date | None = None
    email: str | None = None
    phone: str | None = None
    note: str | None = None
    is_active: bool = True


class ClientUpdate(Schema):
    first_name: str | None = None
    last_name: str | None = None
    birth_date: date | None = None
    email: str | None = None
    phone: str | None = None
    note: str | None = None
    is_active: bool | None = None


class ClientResponse(ClientCreate):
    id: int
    advisor_id: int
    created_at: datetime
    updated_at: datetime

