from datetime import datetime
from app.schemas.common import Schema


class BucketCreate(Schema):
    name: str
    sort_order: int | None = None


class BucketUpdate(Schema):
    name: str | None = None
    sort_order: int | None = None


class BucketResponse(BucketCreate):
    id: int
    advisor_id: int | None
    created_at: datetime

