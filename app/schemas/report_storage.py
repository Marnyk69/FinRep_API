from datetime import date, datetime
from typing import Any, ClassVar

from pydantic import Field

from app.schemas.common import CurrencyCode, Schema


class LayoutRequest(Schema):
    document: dict[str, Any]
    # Revision the client last read; omit when creating. Prevents two browser
    # tabs from silently overwriting each other's changes.
    revision: int | None = Field(default=None, ge=1)


class LayoutResponse(Schema):
    client_id: int
    document: dict[str, Any]
    revision: int
    updated_at: datetime


class TemplateCreate(Schema):
    name: str = Field(min_length=1, max_length=150)
    document: dict[str, Any]


class TemplateUpdate(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    document: dict[str, Any] | None = None
    revision: int = Field(ge=1)


class TemplateSummary(Schema):
    id: int
    name: str
    revision: int
    updated_at: datetime


class TemplateResponse(TemplateSummary):
    document: dict[str, Any]


class SavedReportCreate(Schema):
    # Without this the general 10 000 character limit for texts would reject
    # every PDF larger than about 7 kB.
    large_text_input: ClassVar[frozenset] = frozenset({"pdf_base64"})

    title: str = Field(min_length=1, max_length=200)
    as_of_date: date
    currency_code: CurrencyCode
    # Layout and the numbers shown, copied at the time of saving.
    document: dict[str, Any]
    # Optional rendered PDF, base64 encoded (at most 20 MiB decoded).
    pdf_base64: str | None = Field(default=None, max_length=28 * 1024 * 1024)


class SavedReportSummary(Schema):
    id: int
    client_id: int
    created_by: int
    title: str
    as_of_date: date
    currency_code: CurrencyCode
    has_pdf: bool
    pdf_sha256: str | None        # SHA-256 of the stored PDF (hex)
    created_at: datetime


class SavedReportResponse(SavedReportSummary):
    document: dict[str, Any]
    # Outputs of the database for this client at the time of saving, copied by
    # the API itself (not sent by the frontend). Null for older reports.
    source_data: dict[str, Any] | None


class ReportDeletionResponse(Schema):
    report_id: int
    client_id: int
    created_by: int
    as_of_date: date
    currency_code: CurrencyCode
    created_at: datetime
    document_sha256: str
    pdf_sha256: str | None
    deleted_at: datetime
    deleted_by: int | None        # null = database administrator
    deleted_with_client: bool
