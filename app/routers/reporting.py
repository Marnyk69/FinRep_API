from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core import ratelimit
from app.core.access import get_account_product, get_client
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.ownership import AccountOwnership
from app.schemas.reporting import (
    AllocationResponse, CalcIssueResponse, ClientAssetResponse, ClientLiabilityResponse, NetWorthResponse,
    PortfolioProductResponse, PortfolioSummaryResponse, PortfolioTimeseriesResponse, ProductTimeseriesResponse,
    RefreshResponse,
)
from app.services import reporting

router = APIRouter(prefix="/clients", tags=["Reports"], dependencies=[Depends(get_current_user)])
# Not under a client: the recalculation covers all clients of the advisor.
refresh_router = APIRouter(tags=["Reports"], dependencies=[Depends(get_current_user)])


@refresh_router.post("/reports/refresh", response_model=RefreshResponse)
def refresh_reports(
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    """Recalculate the advisor's own holdings as of today and rebuild the
    outputs of his clients, so that data entered now can be reported now.
    The calculation itself stays in the database (public.refresh_my_reports)."""
    ratelimit.limit_report_refresh(db.info["advisor_id"])
    try:
        return reporting.refresh_own_reports(currency, db)
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "P0002":
            raise HTTPException(404, "Currency not found") from exc
        raise                 # lock timeout -> 503 with Retry-After (app/main.py)


def report_range(date_from: date | None = None, date_to: date | None = None):
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(422, "date_from must not be after date_to")
    return date_from, date_to


@router.get("/{client_id}/reports/portfolio", response_model=list[PortfolioProductResponse])
def portfolio_report(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_portfolio_products(client_id, currency, db)


@router.get("/{client_id}/reports/portfolio/summary", response_model=PortfolioSummaryResponse | None)
def portfolio_summary(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_portfolio_summary(client_id, currency, db)


@router.get("/{client_id}/reports/portfolio/graph", response_model=list[PortfolioTimeseriesResponse])
def portfolio_graph(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    period: tuple[date | None, date | None] = Depends(report_range),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_portfolio_timeseries(client_id, currency, *period, db)


@router.get("/{client_id}/reports/account-products/{account_product_id}/graph", response_model=list[ProductTimeseriesResponse])
def product_graph(
    client_id: int,
    account_product_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    period: tuple[date | None, date | None] = Depends(report_range),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    holding = get_account_product(db, account_product_id)
    owner = db.query(AccountOwnership).filter(
        AccountOwnership.account_id == holding.account_id, AccountOwnership.client_id == client_id,
    ).first()
    if owner is None:
        raise HTTPException(404, "Account product not found for this client")
    return reporting.get_product_timeseries(client_id, account_product_id, currency, *period, db)



@router.get("/{client_id}/reports/allocation", response_model=list[AllocationResponse])
def allocation_report(
    client_id: int,
    dimension: Literal["region", "currency", "class", "subclass"] | None = None,
    db: Session = Depends(get_db),
):
    # Values are in CZK; the sum of one dimension equals the client's portfolio value.
    get_client(db, client_id)
    return reporting.get_allocation(client_id, dimension, db)


@router.get("/{client_id}/reports/issues", response_model=list[CalcIssueResponse])
def calculation_issues(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    # Holdings in the portfolio that the last calculation had to skip.
    get_client(db, client_id)
    return reporting.get_calc_issues(client_id, currency, db)


@router.get("/{client_id}/reports/net-worth", response_model=NetWorthResponse | None)
def net_worth(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_net_worth(client_id, currency, db)


@router.get("/{client_id}/reports/assets", response_model=list[ClientAssetResponse])
def asset_report(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_client_assets(client_id, currency, db)


@router.get("/{client_id}/reports/liabilities", response_model=list[ClientLiabilityResponse])
def liability_report(
    client_id: int,
    currency: str = Query(default="CZK", pattern=r"^[A-Z]{3}$"),
    db: Session = Depends(get_db),
):
    get_client(db, client_id)
    return reporting.get_client_liabilities(client_id, currency, db)
