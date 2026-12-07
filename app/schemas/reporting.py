from datetime import date, datetime
from app.schemas.common import Amount, CurrencyCode, Schema


class PeriodReturns(Schema):
    initial_value_1y: Amount | None
    net_deposits_1y: Amount | None
    income_1y: Amount | None
    gain_1y: Amount | None
    twr_1y: Amount | None
    xirr_1y: Amount | None
    initial_value_3y: Amount | None
    net_deposits_3y: Amount | None
    income_3y: Amount | None
    gain_3y: Amount | None
    twr_3y: Amount | None
    twr_3y_annualized: Amount | None
    xirr_3y: Amount | None
    initial_value_5y: Amount | None
    net_deposits_5y: Amount | None
    income_5y: Amount | None
    gain_5y: Amount | None
    twr_5y: Amount | None
    twr_5y_annualized: Amount | None
    xirr_5y: Amount | None
    twr_gap: str | None = None


class PortfolioProductResponse(PeriodReturns):
    advisor_id: int
    client_id: int
    client_name: str | None
    account_id: int
    account_name: str | None
    bucket_name: str | None
    account_product_id: int
    product_id: int
    product_title: str | None
    isin: str | None
    currency_code: CurrencyCode
    as_of_date: date
    start_date: date | None
    end_value_date: date | None
    holding_years: Amount | None
    ownership_share: Amount | None
    initial_value: Amount | None
    deposits: Amount | None
    withdrawals: Amount | None
    net_deposits: Amount | None
    income: Amount | None
    end_value: Amount | None
    total_gain: Amount | None
    portfolio_weight: Amount | None
    money_multiple: Amount | None
    xirr: Amount | None
    twr: Amount | None
    twr_annualized: Amount | None
    refreshed_at: datetime


class PortfolioSummaryResponse(PeriodReturns):
    advisor_id: int
    client_id: int
    client_name: str | None
    currency_code: CurrencyCode
    as_of_date: date
    start_date: date | None
    end_value_date: date | None
    oldest_end_value_date: date | None
    holding_years: Amount | None
    account_count: int | None
    product_count: int | None
    active_product_count: int | None
    initial_value: Amount | None
    deposits: Amount | None
    withdrawals: Amount | None
    net_deposits: Amount | None
    income: Amount | None
    end_value: Amount | None
    total_gain: Amount | None
    money_multiple: Amount | None
    xirr: Amount | None
    twr: Amount | None
    twr_annualized: Amount | None
    refreshed_at: datetime


class PortfolioTimeseriesResponse(Schema):
    advisor_id: int
    client_id: int
    client_name: str | None
    currency_code: CurrencyCode
    value_date: date
    value: Amount | None
    initial_value: Amount | None
    cum_deposits: Amount | None
    cum_withdrawals: Amount | None
    cum_income: Amount | None
    net_invested: Amount | None
    gain: Amount | None
    twr: Amount | None
    drawdown: Amount | None
    refreshed_at: datetime


class ProductTimeseriesResponse(PortfolioTimeseriesResponse):
    account_product_id: int
    account_name: str | None
    product_title: str | None



class AllocationResponse(PeriodReturns):
    """One item of a dimension with the returns of its part of the portfolio
    (CZK; calculated as a small portfolio of the holdings' shares)."""
    advisor_id: int
    client_id: int
    client_name: str | None
    dimension: str            # region | currency | class | subclass
    item_code: str            # e.g. europe, USD, equity, equity_europe; 'unclassified' = missing weights
    item_name: str
    parent_code: str | None   # subclass: code of its class
    sort_order: int | None
    value_czk: Amount         # 0 = only products sold within the periods
    weight: Amount | None     # share within the client and dimension
    as_of_date: date
    start_date: date | None
    initial_value: Amount | None
    deposits: Amount | None
    withdrawals: Amount | None
    net_deposits: Amount | None
    income: Amount | None
    total_gain: Amount | None
    money_multiple: Amount | None
    xirr: Amount | None
    twr: Amount | None
    twr_annualized: Amount | None
    refreshed_at: datetime


class CalcIssueResponse(Schema):
    """A problem of a holding found by the calculation (codes: sql/reporting.sql).
    severity 'error': the holding could not be calculated and is missing from
    the report (or shown with an older calculation); 'warning': it is
    calculated, with the caveat given by the issue and detail."""
    advisor_id: int
    client_id: int
    client_name: str | None
    account_id: int
    account_name: str | None
    account_product_id: int
    product_id: int
    product_title: str | None
    currency_code: CurrencyCode
    as_of_date: date
    severity: str             # error | warning
    issue: str                # e.g. missing_rate, no_valuation, artificial_withdrawal
    detail: str | None        # e.g. the amount and day of an assumed withdrawal
    refreshed_at: datetime


class ClientAssetResponse(Schema):
    advisor_id: int
    client_id: int
    client_name: str | None
    asset_id: int
    currency_code: CurrencyCode
    as_of_date: date
    title: str | None
    asset_class_name: str | None
    asset_subclass_name: str | None
    is_investment: bool | None
    ownership_share: Amount | None
    value: Amount | None          # client's share; null = exchange rate missing
    value_date: date | None
    value_source: str             # valuation | purchase
    refreshed_at: datetime


class ClientLiabilityResponse(Schema):
    advisor_id: int
    client_id: int
    client_name: str | None
    liability_id: int
    currency_code: CurrencyCode
    as_of_date: date
    title: str | None
    liability_type_name: str | None
    ownership_share: Amount | None
    balance: Amount | None        # client's share, positive; null = exchange rate missing
    balance_date: date | None
    balance_source: str           # balance | principal
    refreshed_at: datetime


class NetWorthResponse(Schema):
    advisor_id: int
    client_id: int
    client_name: str | None
    currency_code: CurrencyCode
    as_of_date: date
    investments_value: Amount
    assets_value: Amount
    liabilities_value: Amount
    net_worth: Amount             # investments + assets - liabilities
    asset_count: int
    liability_count: int
    unconverted_count: int        # items without an exchange rate, missing from the totals
    refreshed_at: datetime


class RefreshResponse(Schema):
    currency_code: CurrencyCode
    as_of_date: date
    calculated_holdings: int
    skipped_holdings: int         # errors listed by /clients/{id}/reports/issues
