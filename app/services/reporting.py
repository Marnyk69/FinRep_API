from datetime import date
from sqlalchemy import text
from sqlalchemy.orm import Session


def get_portfolio_products(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_portfolio_products
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
        ORDER BY account_id, account_product_id
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().all()


def get_portfolio_summary(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_portfolio_summary
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().one_or_none()


def get_portfolio_timeseries(
    client_id: int, currency: str, date_from: date | None, date_to: date | None, db: Session,
):
    return db.execute(text("""
        SELECT * FROM public.rpt_portfolio_timeseries
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
          AND (CAST(:date_from AS DATE) IS NULL OR value_date >= :date_from)
          AND (CAST(:date_to AS DATE) IS NULL OR value_date <= :date_to)
        ORDER BY value_date
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
        "date_from": date_from, "date_to": date_to,
    }).mappings().all()


def get_product_timeseries(
    client_id: int, account_product_id: int, currency: str,
    date_from: date | None, date_to: date | None, db: Session,
):
    return db.execute(text("""
        SELECT * FROM public.rpt_product_timeseries
        WHERE client_id = :client_id
          AND account_product_id = :account_product_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
          AND (CAST(:date_from AS DATE) IS NULL OR value_date >= :date_from)
          AND (CAST(:date_to AS DATE) IS NULL OR value_date <= :date_to)
        ORDER BY value_date
    """), {
        "client_id": client_id, "account_product_id": account_product_id,
        "advisor_id": db.info["advisor_id"], "currency": currency,
        "date_from": date_from, "date_to": date_to,
    }).mappings().all()



def get_allocation(client_id: int, dimension: str | None, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_client_allocation
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND (CAST(:dimension AS TEXT) IS NULL OR dimension = :dimension)
        ORDER BY dimension, sort_order NULLS LAST, value_czk DESC, item_code
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "dimension": dimension,
    }).mappings().all()


def get_calc_issues(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_calc_issues
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
        ORDER BY account_id, account_product_id, severity, issue
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().all()


def get_client_assets(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_client_assets
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
        ORDER BY value DESC NULLS LAST, asset_id
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().all()


def get_client_liabilities(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_client_liabilities
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
        ORDER BY balance DESC NULLS LAST, liability_id
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().all()


def get_net_worth(client_id: int, currency: str, db: Session):
    return db.execute(text("""
        SELECT * FROM public.rpt_client_net_worth
        WHERE client_id = :client_id
          AND advisor_id = :advisor_id
          AND currency_code = :currency
    """), {
        "client_id": client_id, "advisor_id": db.info["advisor_id"], "currency": currency,
    }).mappings().one_or_none()


def refresh_own_reports(currency: str, db: Session):
    """Recalculate the logged-in advisor's holdings and rebuild his clients' outputs."""
    db.execute(text("SELECT public.refresh_my_reports(CAST(:currency AS CHAR(3)))"), {"currency": currency})
    db.commit()
    return db.execute(text("""
        SELECT CAST(:currency AS CHAR(3)) AS currency_code,
               CURRENT_DATE AS as_of_date,
               (SELECT count(*) FROM public.account_product_metrics m
                WHERE m.advisor_id = :advisor_id AND m.currency_code = :currency
                  AND m.as_of_date = CURRENT_DATE) AS calculated_holdings,
               (SELECT count(*) FROM public.account_product_issues i
                WHERE i.advisor_id = :advisor_id AND i.currency_code = :currency
                  AND i.severity = 'error') AS skipped_holdings
    """), {"advisor_id": db.info["advisor_id"], "currency": currency}).mappings().one()


def get_projection(client_id: int, db: Session):
    """Simulated outlook of the client's portfolio as written by the worker."""
    keys = {"client_id": client_id, "advisor_id": db.info["advisor_id"]}
    info = db.execute(text("""
        SELECT i.*,
               -- recalculate when the portfolio outputs, the proposed split
               -- or the index returns are newer
               (EXISTS (SELECT 1 FROM public.rpt_client_allocation a
                        WHERE a.client_id = i.client_id AND a.refreshed_at > i.calculated_at)
                OR EXISTS (SELECT 1 FROM public.client_sim_allocations t
                           WHERE t.client_id = i.client_id AND t.updated_at > i.calculated_at)
                OR EXISTS (SELECT 1 FROM public.account_ownership o
                           JOIN public.account_products ap ON ap.account_id = o.account_id
                           JOIN public.products p ON p.id = ap.product_id
                           WHERE o.client_id = i.client_id AND p.updated_at > i.calculated_at)
                OR (SELECT max(r.loaded_at) FROM public.index_returns r) > i.calculated_at
                OR i.has_target <> EXISTS (SELECT 1 FROM public.client_sim_allocations t
                                           WHERE t.client_id = i.client_id)) AS stale
        FROM public.rpt_client_projection_info i
        WHERE i.client_id = :client_id AND i.advisor_id = :advisor_id
    """), keys).mappings().one_or_none()
    rows = db.execute(text("""
        SELECT scenario, month_index, value_date, p10, p50, p90
        FROM public.rpt_client_projection
        WHERE client_id = :client_id AND advisor_id = :advisor_id
        ORDER BY scenario, month_index
    """), keys).mappings().all()
    def point(row):
        return {key: value for key, value in row.items() if key != "scenario"}

    detail = None
    if info and info["missing_ter"]:
        detail = ("The outlook after costs is not available: the TER of "
                  f"{len(info['missing_ter'])} simulated product(s) is missing (see info.missing_ter)")
    return {
        "info": {k: v for k, v in info.items() if k != "stale"} if info else None,
        "stale": bool(info["stale"]) if info else False,
        "detail": detail,
        "current": [point(row) for row in rows if row["scenario"] == "current"],
        "target": [point(row) for row in rows if row["scenario"] == "target"],
    }
