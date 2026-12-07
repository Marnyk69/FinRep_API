from datetime import date, datetime
from typing import Any, ClassVar

from pydantic import Field

from app.schemas.common import CurrencyCode, Schema


class LayoutRequest(Schema):
    document: dict[str, Any]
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
    large_text_input: ClassVar[frozenset] = frozenset({"pdf_base64"})

    title: str = Field(min_length=1, max_length=200)
    as_of_date: date
    currency_code: CurrencyCode
    document: dict[str, Any]
    pdf_base64: str | None = Field(default=None, max_length=28 * 1024 * 1024)


class SavedReportSummary(Schema):
    id: int
    client_id: int
    created_by: int
    title: str
    as_of_date: date
    currency_code: CurrencyCode
    has_pdf: bool
    pdf_sha256: str | None
    created_at: datetime


class SavedReportResponse(SavedReportSummary):
    document: dict[str, Any]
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
    deleted_by: int | None
    deleted_with_client: bool
