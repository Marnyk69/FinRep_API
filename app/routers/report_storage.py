"""Report layouts, reusable templates and finished (immutable) reports."""
import base64
import binascii
import os

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func
from sqlalchemy.orm import Session, undefer

from app.core.access import Page, get_client, get_owned_record, paginate
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.report_storage import ClientReport, ClientReportDeletion, ClientReportLayout, ReportTemplate
from app.schemas.report_storage import (
    LayoutRequest, LayoutResponse, ReportDeletionResponse, SavedReportCreate, SavedReportResponse,
    SavedReportSummary, TemplateCreate, TemplateResponse, TemplateSummary, TemplateUpdate,
)
from app.schemas.reporting import (
    AllocationResponse, CalcIssueResponse, ClientAssetResponse, ClientLiabilityResponse, NetWorthResponse,
    PortfolioProductResponse, PortfolioSummaryResponse,
)
from app.schemas.projection import ProjectionResponse
from app.services import reporting

router = APIRouter(tags=["Report Storage"], dependencies=[Depends(get_current_user)])

MAX_PDF_BYTES = 20 * 1024 * 1024
# PDFs live in the database. Total size of the PDFs one advisor may keep;
# 0 = unlimited.
PDF_QUOTA_BYTES = int(os.getenv("REPORT_STORAGE_LIMIT_MB", "1024")) * 1024 * 1024


def check_revision(obj, revision):
    if revision != obj.revision:
        raise HTTPException(409, "The record was changed in the meantime; reload it and repeat the change")


# ---------------------------------------------------------------- layouts
@router.get("/clients/{client_id}/report-layout", response_model=LayoutResponse | None)
def read_layout(client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id)
    return db.query(ClientReportLayout).filter(
        ClientReportLayout.client_id == client_id,
        ClientReportLayout.advisor_id == db.info["advisor_id"],
    ).first()


@router.put("/clients/{client_id}/report-layout", response_model=LayoutResponse)
def save_layout(client_id: int, data: LayoutRequest, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)      # serializes concurrent saves of one client
    obj = db.query(ClientReportLayout).filter(
        ClientReportLayout.client_id == client_id,
        ClientReportLayout.advisor_id == db.info["advisor_id"],
    ).first()
    if obj is None:
        if data.revision is not None:
            raise HTTPException(409, "The layout no longer exists; save it without a revision")
        obj = ClientReportLayout(client_id=client_id, advisor_id=db.info["advisor_id"], document=data.document)
        db.add(obj)
    else:
        if data.revision is None:
            raise HTTPException(409, "The layout already exists; send the revision you last read")
        check_revision(obj, data.revision)
        obj.document = data.document
        obj.revision = obj.revision + 1
        obj.updated_at = func.clock_timestamp()
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/clients/{client_id}/report-layout")
def delete_layout(client_id: int, db: Session = Depends(get_db)):
    get_client(db, client_id, lock=True)
    deleted = db.query(ClientReportLayout).filter(
        ClientReportLayout.client_id == client_id,
        ClientReportLayout.advisor_id == db.info["advisor_id"],
    ).delete(synchronize_session=False)
    if not deleted:
        raise HTTPException(404, "Layout not found")
    db.commit()
    return {"message": "Layout deleted"}


# -------------------------------------------------------------- templates
@router.get("/report-templates", response_model=list[TemplateSummary])
def list_templates(page: Page = Depends(), db: Session = Depends(get_db)):
    query = db.query(ReportTemplate).filter(ReportTemplate.advisor_id == db.info["advisor_id"])
    return paginate(query, page, ReportTemplate.name, ReportTemplate.id)


@router.post("/report-templates", response_model=TemplateResponse)
def create_template(data: TemplateCreate, db: Session = Depends(get_db)):
    obj = ReportTemplate(**data.model_dump(), advisor_id=db.info["advisor_id"])
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@router.get("/report-templates/{template_id}", response_model=TemplateResponse)
def read_template(template_id: int, db: Session = Depends(get_db)):
    return get_owned_record(db, ReportTemplate, template_id)


@router.patch("/report-templates/{template_id}", response_model=TemplateResponse)
def update_template(template_id: int, data: TemplateUpdate, db: Session = Depends(get_db)):
    obj = get_owned_record(db, ReportTemplate, template_id, lock=True)
    check_revision(obj, data.revision)
    if data.name is not None:
        obj.name = data.name
    if data.document is not None:
        obj.document = data.document
    obj.revision = obj.revision + 1
    obj.updated_at = func.clock_timestamp()
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/report-templates/{template_id}")
def delete_template(template_id: int, db: Session = Depends(get_db)):
    db.delete(get_owned_record(db, ReportTemplate, template_id, lock=True))
    db.commit()
    return {"message": "Template deleted"}


# ---------------------------------------------------------- saved reports
def report_query(db, client_id):
    get_client(db, client_id)
    return db.query(ClientReport).filter(
        ClientReport.client_id == client_id, ClientReport.advisor_id == db.info["advisor_id"]
    )


def summary_columns():
    return (
        ClientReport.id, ClientReport.client_id, ClientReport.created_by, ClientReport.title,
        ClientReport.as_of_date, ClientReport.currency_code, ClientReport.created_at,
        ClientReport.pdf.isnot(None).label("has_pdf"), ClientReport.pdf_sha256,
    )


def capture_source_data(db, client_id, currency):
    """What the database outputs say about the client right now. Stored with
    the report so that it documents the calculated numbers independently of
    the document sent by the frontend (time series are left out for size)."""
    def one(schema, row):
        return None if row is None else schema.model_validate(row).model_dump(mode="json")

    def many(schema, rows):
        return [schema.model_validate(row).model_dump(mode="json") for row in rows]

    return {
        "currency_code": currency,
        "summary": one(PortfolioSummaryResponse, reporting.get_portfolio_summary(client_id, currency, db)),
        "products": many(PortfolioProductResponse, reporting.get_portfolio_products(client_id, currency, db)),
        "allocation": many(AllocationResponse, reporting.get_allocation(client_id, None, db)),
        "net_worth": one(NetWorthResponse, reporting.get_net_worth(client_id, currency, db)),
        "assets": many(ClientAssetResponse, reporting.get_client_assets(client_id, currency, db)),
        "liabilities": many(ClientLiabilityResponse, reporting.get_client_liabilities(client_id, currency, db)),
        "issues": many(CalcIssueResponse, reporting.get_calc_issues(client_id, currency, db)),
        "projection": ProjectionResponse.model_validate(
            reporting.get_projection(client_id, db)).model_dump(mode="json"),
    }


@router.get("/clients/{client_id}/saved-reports", response_model=list[SavedReportSummary])
def list_reports(client_id: int, page: Page = Depends(), db: Session = Depends(get_db)):
    query = report_query(db, client_id).with_entities(*summary_columns())
    return paginate(query, page, ClientReport.created_at.desc(), ClientReport.id.desc())


@router.post("/clients/{client_id}/saved-reports", response_model=SavedReportSummary)
def create_report(client_id: int, data: SavedReportCreate, db: Session = Depends(get_db)):
    get_client(db, client_id)
    pdf = None
    if data.pdf_base64 is not None:
        try:
            pdf = base64.b64decode(data.pdf_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "pdf_base64 is not valid base64")
        if len(pdf) > MAX_PDF_BYTES:
            raise HTTPException(413, "The PDF is larger than 20 MiB")
        if not pdf.startswith(b"%PDF-"):
            raise HTTPException(422, "pdf_base64 is not a PDF file")
        if PDF_QUOTA_BYTES > 0:
            stored = db.query(func.coalesce(func.sum(func.octet_length(ClientReport.pdf)), 0)).filter(
                ClientReport.advisor_id == db.info["advisor_id"]
            ).scalar()
            if stored + len(pdf) > PDF_QUOTA_BYTES:
                raise HTTPException(413, "The storage for report PDFs is full; delete older reports "
                                         "or save this one without the PDF")
    obj = ClientReport(
        client_id=client_id, advisor_id=db.info["advisor_id"], created_by=db.info["advisor_id"],
        title=data.title, as_of_date=data.as_of_date, currency_code=data.currency_code,
        document=data.document, pdf=pdf,
        source_data=capture_source_data(db, client_id, data.currency_code),
    )
    db.add(obj)
    db.commit()
    return report_query(db, client_id).with_entities(*summary_columns()).filter(ClientReport.id == obj.id).one()


@router.get("/clients/{client_id}/saved-reports/{report_id}", response_model=SavedReportResponse)
def read_report(client_id: int, report_id: int, db: Session = Depends(get_db)):
    row = report_query(db, client_id).with_entities(
        *summary_columns(), ClientReport.document, ClientReport.source_data
    ).filter(ClientReport.id == report_id).first()
    if row is None:
        raise HTTPException(404, "Report not found")
    return row


@router.get("/clients/{client_id}/saved-reports/{report_id}/pdf")
def download_report_pdf(client_id: int, report_id: int, db: Session = Depends(get_db)):
    obj = report_query(db, client_id).options(undefer(ClientReport.pdf)).filter(
        ClientReport.id == report_id
    ).first()
    if obj is None or obj.pdf is None:
        raise HTTPException(404, "Report PDF not found")
    return Response(
        content=bytes(obj.pdf), media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="report-{obj.id}.pdf"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/saved-reports/deletions", response_model=list[ReportDeletionResponse])
def list_report_deletions(page: Page = Depends(), db: Session = Depends(get_db)):
    """Trace of deleted reports (also of deleted clients): what existed and
    when it was removed. Identifiers, dates and fingerprints only."""
    query = db.query(ClientReportDeletion).filter(ClientReportDeletion.advisor_id == db.info["advisor_id"])
    return paginate(query, page, ClientReportDeletion.deleted_at.desc(), ClientReportDeletion.report_id.desc())


# Finished reports are immutable: there is no update endpoint (and no UPDATE policy).
# A deleted report leaves a row in client_report_deletions (database trigger).
@router.delete("/clients/{client_id}/saved-reports/{report_id}")
def delete_report(client_id: int, report_id: int, db: Session = Depends(get_db)):
    deleted = report_query(db, client_id).filter(ClientReport.id == report_id).delete(synchronize_session=False)
    if not deleted:
        raise HTTPException(404, "Report not found")
    db.commit()
    return {"message": "Report deleted"}
