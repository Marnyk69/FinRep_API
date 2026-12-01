from sqlalchemy import BigInteger, Boolean, CHAR, Column, Computed, Date, DateTime, ForeignKey, Identity, Integer, LargeBinary, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred

from app.core.database import Base


class ClientReportLayout(Base):
    __tablename__ = "client_report_layouts"
    __table_args__ = {"schema": "public"}

    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    document = Column(JSONB, nullable=False)
    revision = Column(Integer, nullable=False, server_default=text("1"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ReportTemplate(Base):
    __tablename__ = "report_templates"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    name = Column(Text, nullable=False)
    document = Column(JSONB, nullable=False)
    revision = Column(Integer, nullable=False, server_default=text("1"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClientReport(Base):
    __tablename__ = "client_reports"
    __table_args__ = {"schema": "public"}

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    client_id = Column(BigInteger, ForeignKey("public.clients.id", ondelete="CASCADE"), nullable=False)
    advisor_id = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    created_by = Column(BigInteger, ForeignKey("public.users.id"), nullable=False)
    title = Column(Text, nullable=False)
    as_of_date = Column(Date, nullable=False)
    currency_code = Column(CHAR(3), ForeignKey("public.currencies.code"), nullable=False)
    # Large columns are loaded only when asked for (detail / PDF download).
    document = deferred(Column(JSONB, nullable=False))
    pdf = deferred(Column(LargeBinary, nullable=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # Database outputs of the client copied by the API when the report was saved.
    source_data = deferred(Column(JSONB, nullable=True))
    # Fingerprint of the PDF, computed by the database.
    pdf_sha256 = Column(Text, Computed("encode(sha256(pdf), 'hex')", persisted=True), nullable=True)


class ClientReportDeletion(Base):
    """Trace of a deleted report; written by a database trigger only."""
    __tablename__ = "client_report_deletions"
    __table_args__ = {"schema": "public"}

    report_id = Column(BigInteger, primary_key=True, autoincrement=False)
    client_id = Column(BigInteger, nullable=False)
    advisor_id = Column(BigInteger, nullable=False)
    created_by = Column(BigInteger, nullable=False)
    as_of_date = Column(Date, nullable=False)
    currency_code = Column(CHAR(3), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False)
    document_sha256 = Column(Text, nullable=False)
    pdf_sha256 = Column(Text, nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    deleted_by = Column(BigInteger, nullable=True)
    deleted_with_client = Column(Boolean, nullable=False)
