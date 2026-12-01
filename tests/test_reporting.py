from decimal import Decimal

import psycopg2
from psycopg2.extras import RealDictCursor
import pytest

from app.schemas.reporting import (
    PortfolioProductResponse, PortfolioSummaryResponse, PortfolioTimeseriesResponse, ProductTimeseriesResponse,
)


REPORTS = [
    ("portfolio", "rpt_portfolio_products", PortfolioProductResponse),
    ("portfolio/summary", "rpt_portfolio_summary", PortfolioSummaryResponse),
    ("portfolio/graph", "rpt_portfolio_timeseries", PortfolioTimeseriesResponse),
    ("account-products/1/graph", "rpt_product_timeseries", ProductTimeseriesResponse),
]
GRAPHS = ["portfolio/graph", "account-products/1/graph"]


def checked(response):
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("path,table,schema", REPORTS)
def test_reports_match_database_columns_and_values(api, headers, admin, path, table, schema):
    with admin.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT * FROM public.{table} WHERE client_id=1 AND currency_code='CZK'")
        rows = cur.fetchall()
    # A missing/new SQL column must not silently disappear from the API.
    assert set(rows[0]) == set(schema.model_fields)
    expected = [schema.model_validate(row).model_dump(mode="json") for row in rows]
    response = checked(api.get(f"/clients/1/reports/{path}", headers=headers(1)))
    if table == "rpt_portfolio_summary":
        assert response == expected[0]
    else:
        assert sorted(response, key=str) == sorted(expected, key=str)


@pytest.mark.parametrize("path,table,schema", REPORTS)
def test_reports_require_client_access(api, headers, path, table, schema):
    url = f"/clients/1/reports/{path}"
    assert api.get(url).status_code == 401
    for actor in (2, 3):
        assert api.get(url, headers=headers(actor)).status_code == 404
    assert api.get(f"/clients/999999/reports/{path}", headers=headers(1)).status_code == 404
    assert api.get(url, params={"currency": "czk"}, headers=headers(1)).status_code == 422


def test_period_returns_summary_and_precision(api, headers):
    auth = headers(1)
    product = checked(api.get("/clients/1/reports/portfolio", headers=auth))[0]
    summary = checked(api.get("/clients/1/reports/portfolio/summary", headers=auth))
    for row in (product, summary):
        assert row["gain_1y"] == "10.123456789123456789"
        assert row["twr_3y_annualized"] == "0.0612345678"
        assert row["twr_5y"] is None
        assert row["xirr_5y"] is None
    assert summary["end_value"] == "110.123456789123456789"
    assert (summary["account_count"], summary["product_count"], summary["active_product_count"]) == (1, 2, 1)
    assert summary["oldest_end_value_date"] == "2026-09-15"
    euro = checked(api.get("/clients/1/reports/portfolio/summary?currency=EUR", headers=auth))
    assert euro["end_value"] == "4.4"
    assert checked(api.get("/clients/1/reports/portfolio/summary?currency=USD", headers=auth)) is None
    assert checked(api.get("/clients/3/reports/portfolio/summary", headers=headers(3))) is None


@pytest.mark.parametrize("path", GRAPHS)
def test_graph_order_currency_range_and_empty_result(api, headers, path):
    auth = headers(1)
    url = f"/clients/1/reports/{path}"
    rows = checked(api.get(url, headers=auth))
    assert [row["value_date"] for row in rows] == ["2026-01-01", "2026-09-30"]
    assert rows[0]["drawdown"] is None
    assert rows[1]["drawdown"] == "-0.0123456789"
    assert rows[1]["value"] == "110.123456789123456789"
    for bounds in (
        {"date_from": "2026-09-30"},
        {"date_from": "2026-09-30", "date_to": "2026-09-30"},
    ):
        # Filtering does not rebase cumulative cash flows or returns.
        assert checked(api.get(url, params=bounds, headers=auth)) == rows[1:]
    assert checked(api.get(url, params={"date_to": "2026-01-01"}, headers=auth)) == rows[:1]
    assert checked(api.get(url, params={"date_from": "2026-10-01"}, headers=auth)) == []
    assert checked(api.get(url, params={"currency": "USD"}, headers=auth)) == []
    euro = checked(api.get(url, params={"currency": "EUR"}, headers=auth))
    assert len(euro) == 1 and euro[0]["value"] == "4.4"


@pytest.mark.parametrize("path", GRAPHS)
@pytest.mark.parametrize("params", [
    {"date_from": "invalid"}, {"date_to": "2026-02-30"},
    {"date_from": "2026-10-01", "date_to": "2026-01-01"},
])
def test_graph_invalid_range(api, headers, path, params):
    assert api.get(f"/clients/1/reports/{path}", params=params, headers=headers(1)).status_code == 422


def test_holding_graph_requires_client_ownership_and_keeps_share(api, headers, admin):
    auth = headers(1)
    client = checked(api.post("/clients/", headers=auth, json={"first_name": "Graph", "last_name": "Coowner"}))["id"]
    try:
        url = f"/clients/{client}/reports/account-products/1/graph"
        assert api.get(url, headers=auth).status_code == 404  # Same advisor, unrelated client.
        assert api.get("/clients/1/reports/account-products/2/graph", headers=auth).status_code == 404
        assert api.get("/clients/1/reports/account-products/999999/graph", headers=auth).status_code == 404
        checked(api.put("/accounts/1/owners", headers=auth, json=[
            {"client_id": 1, "ownership_share": "0.6"}, {"client_id": client, "ownership_share": "0.4"},
        ]))
        with admin.cursor() as cur:
            cur.execute("""INSERT INTO rpt_product_timeseries
                (advisor_id,client_id,account_product_id,currency_code,value_date,value)
                VALUES (1,%s,1,'CZK','2026-09-30',44)""", (client,))
        rows = checked(api.get(url, headers=auth))
        assert len(rows) == 1 and rows[0]["value"] == "44"
        assert rows[0]["client_id"] == client
        assert checked(api.get("/clients/3/reports/account-products/3/graph", headers=headers(3))) == []
    finally:
        with admin.cursor() as cur:
            cur.execute("SELECT public.delete_client(%s)", (client,))
        checked(api.put("/accounts/1/owners/1", headers=auth, json={"ownership_share": "1"}))


@pytest.mark.parametrize("table,columns,values", [
    ("rpt_portfolio_summary", "as_of_date", "'2026-09-30'"),
    ("rpt_portfolio_timeseries", "value_date", "'2026-09-30'"),
    ("rpt_product_timeseries", "value_date,account_product_id", "'2026-09-30',3"),
])
@pytest.mark.parametrize("advisor", [1, 3])
def test_report_tables_are_readonly_even_for_service_admin(direct, table, columns, values, advisor):
    with direct(advisor=advisor).cursor() as cur:
        cur.execute(f"UPDATE public.{table} SET currency_code='USD'")
        assert cur.rowcount == 0
        cur.execute(f"DELETE FROM public.{table}")
        assert cur.rowcount == 0
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute(f"""INSERT INTO public.{table}(advisor_id,client_id,currency_code,{columns})
                VALUES (%s,3,'CZK',{values})""", (advisor,))


@pytest.mark.parametrize("role", ["app_backend", "bi_one"])
@pytest.mark.parametrize("procedure", ["refresh_metrics('2026-09-30', 'CZK')", "refresh_reports()"])
def test_advisor_cannot_refresh_global_reports(direct, role, procedure):
    with pytest.raises(psycopg2.Error):
        with direct(role).cursor() as cur:
            cur.execute(f"CALL public.{procedure}")


def test_database_refresh_produces_all_api_schemas(admin):
    # Execute the supplied calculation SQL as owner, then roll back so other tests
    # can still distinguish stored report values from source valuations.
    with admin.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("BEGIN")
        try:
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
            results = {}
            for _, table, schema in REPORTS:
                cur.execute(f"SELECT * FROM public.{table} WHERE client_id=1 AND currency_code='CZK'")
                rows = cur.fetchall()
                assert rows, table
                results[table] = [schema.model_validate(row) for row in rows]
            summary = results["rpt_portfolio_summary"][0]
            assert summary.end_value == Decimal("110")
            assert summary.product_count == summary.active_product_count == 1
            assert summary.twr_1y is None  # Not enough history for an annual period.
            for table in ("rpt_product_timeseries", "rpt_portfolio_timeseries"):
                last = max(results[table], key=lambda row: row.value_date)
                assert last.value == summary.end_value
        finally:
            cur.execute("ROLLBACK")


def test_every_output_carries_the_names(admin):
    # BI reads only the outputs rpt_* (upgrade.sql), so each of them names the
    # client, and the account and product where it has one, by itself.
    with admin.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("BEGIN")
        try:
            # A holding without any data shows up among the issues.
            cur.execute("INSERT INTO account_products(account_id, product_id, currency_code) VALUES (1, 1, 'CZK')")
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
            cur.execute("""SELECT table_name FROM information_schema.columns
                           WHERE table_schema = 'public' AND left(table_name, 4) = 'rpt_'
                             AND column_name = 'client_id' ORDER BY 1""")
            tables = [row["table_name"] for row in cur.fetchall()]
            assert len(tables) == 11
            for table in tables:
                cur.execute(f"""SELECT count(*) AS rows, count(*) FILTER (
                                    WHERE r.client_name IS DISTINCT FROM c.first_name || ' ' || c.last_name) AS wrong
                                FROM public.{table} r JOIN public.clients c ON c.id = r.client_id""")
                counts = cur.fetchone()
                if not table.startswith("rpt_client_projection"):      # written by the worker (test_worker)
                    assert counts["rows"] > 0, table
                assert counts["wrong"] == 0, table
            for table in ("rpt_portfolio_products", "rpt_product_timeseries", "rpt_calc_issues"):
                cur.execute(f"""SELECT count(*) AS rows, count(*) FILTER (
                                    WHERE r.product_title IS DISTINCT FROM p.title
                                       OR r.account_name IS DISTINCT FROM a.name) AS wrong
                                FROM public.{table} r
                                JOIN public.account_products ap ON ap.id = r.account_product_id
                                JOIN public.accounts a ON a.id = ap.account_id
                                JOIN public.products p ON p.id = ap.product_id""")
                counts = cur.fetchone()
                assert counts["rows"] > 0 and counts["wrong"] == 0, table
        finally:
            cur.execute("ROLLBACK")


def test_issues_follow_the_clients_and_the_portfolio(admin):
    # rpt_calc_issues is built per client from account_product_issues like the
    # other outputs: co-owners, names, is_in_portfolio, archive and restore.
    with admin.cursor() as cur:
        cur.execute("BEGIN")
        try:
            cur.execute("INSERT INTO account_products(account_id, product_id, currency_code) "
                        "VALUES (1, 1, 'CZK') RETURNING id")
            empty = cur.fetchone()[0]
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")

            def issues():
                cur.execute("""SELECT client_id, client_name, issue FROM public.rpt_calc_issues
                               WHERE account_product_id = %s ORDER BY client_id""", (empty,))
                return cur.fetchall()

            assert issues() == [(1, "Alice Client", "no_data")]
            # A co-owner of the account gets the row under his own name.
            cur.execute("INSERT INTO clients(advisor_id, first_name, last_name) VALUES (1, 'Co', 'Owner') RETURNING id")
            co = cur.fetchone()[0]
            cur.execute("UPDATE account_ownership SET ownership_share = 0.5 WHERE account_id = 1")
            cur.execute("INSERT INTO account_ownership(account_id, client_id, ownership_share) VALUES (1, %s, 0.5)",
                        (co,))
            cur.execute("CALL public.refresh_reports()")
            assert issues() == [(1, "Alice Client", "no_data"), (co, "Co Owner", "no_data")]
            # A renamed client: the name follows with the next rebuild of the outputs.
            cur.execute("UPDATE clients SET last_name = 'Renamed' WHERE id = %s", (co,))
            cur.execute("CALL public.refresh_reports()")
            assert issues()[1][1] == "Co Renamed"
            # Outside the portfolio: gone from the output, kept in the list of holdings.
            cur.execute("UPDATE account_products SET is_in_portfolio = false WHERE id = %s", (empty,))
            cur.execute("CALL public.refresh_reports()")
            assert issues() == []
            cur.execute("SELECT count(*) FROM public.account_product_issues WHERE account_product_id = %s", (empty,))
            assert cur.fetchone()[0] == 1
            cur.execute("UPDATE account_products SET is_in_portfolio = true WHERE id = %s", (empty,))
            cur.execute("CALL public.refresh_reports()")
            # Archiving removes the client's rows at once, restoring brings them back.
            cur.execute("UPDATE clients SET is_active = false WHERE id = %s", (co,))
            assert [row[0] for row in issues()] == [1]
            cur.execute("UPDATE clients SET is_active = true WHERE id = %s", (co,))
            assert [row[0] for row in issues()] == [1, co]
            # Fixed data: the next calculation drops the issue for both owners.
            cur.execute("""INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value)
                           VALUES (%s, 'CZK', '2026-09-30', 5)""", (empty,))
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
            assert issues() == []
        finally:
            cur.execute("ROLLBACK")


@pytest.fixture
def mixed_portfolio(api, headers, auth_user, admin):
    """A separate advisor with three holdings: a European equity fund, a fund
    split 50/50 between European shares and Czech government bonds, and a
    Japanese equity fund sold in 2025 (value 0, but a gain in the periods)."""
    actor = headers(auth_user["id"])
    with admin.cursor() as cur:
        cur.execute("SELECT code, id FROM product_subclasses")
        subclass = dict(cur.fetchall())

    def post(path, payload):
        return checked(api.post(path, headers=actor, json=payload))

    client = post("/clients", {"first_name": "Split", "last_name": "Returns"})["id"]
    account = post(f"/clients/{client}/accounts", {"account_number": "split-1", "currency_code": "CZK"})["id"]
    holdings = {}
    for name, weights, flows, valuations in (
        ("europe", {"equity_europe": "1"},
         [("2023-01-02", 1, "1000")],
         [("2024-01-01", "1100"), ("2025-01-01", "1180"), ("2026-01-01", "1300"), ("2026-09-30", "1400")]),
        ("mixed", {"equity_europe": "0.5", "bonds_gov_czk": "0.5"},
         [("2024-06-03", 1, "2000"), ("2025-03-03", 1, "500")],
         [("2025-01-01", "2080"), ("2026-01-01", "2650"), ("2026-09-30", "2700")]),
        ("japan", {"equity_japan": "1"},
         [("2023-03-01", 1, "500"), ("2025-06-02", 2, "560")],
         [("2024-01-01", "520"), ("2025-06-02", "0")]),
    ):
        product = post("/products", {"title": name, "product_class_id": 1, "currency_code": "CZK"})["id"]
        for code, weight in weights.items():
            checked(api.put(f"/products/{product}/subclass-weights/{subclass[code]}/2026-01-01",
                            headers=actor, json={"weight": weight}))
        holding = post(f"/accounts/{account}/account-products", {"product_id": product, "currency_code": "CZK"})["id"]
        post(f"/account-products/{holding}/flows", [
            {"currency_code": "CZK", "flow_type_id": kind, "flow_date": day, "value": value}
            for day, kind, value in flows])
        post(f"/account-products/{holding}/valuations", [
            {"currency_code": "CZK", "valuation_date": day, "value": value} for day, value in valuations])
        holdings[name] = holding
    checked(api.post("/reports/refresh", headers=actor))
    yield {"auth": actor, "client": client, "holdings": holdings}
    with admin.cursor() as cur:
        cur.execute("SELECT public.delete_client(id) FROM public.clients WHERE advisor_id=%s", (auth_user["id"],))
        cur.execute("DELETE FROM products WHERE advisor_id=%s", (auth_user["id"],))
        cur.execute("DELETE FROM client_report_deletions WHERE advisor_id=%s", (auth_user["id"],))


AMOUNTS = ("value_czk", "initial_value", "deposits", "withdrawals", "net_deposits", "income", "total_gain",
           "initial_value_1y", "net_deposits_1y", "income_1y", "gain_1y",
           "initial_value_3y", "net_deposits_3y", "income_3y", "gain_3y")
RETURNS = ("xirr", "twr", "twr_annualized", "twr_1y", "xirr_1y", "twr_3y", "twr_3y_annualized", "xirr_3y")


def same(left, right, places=6):
    if left is None or right is None:
        return left is None and right is None
    return abs(Decimal(left) - Decimal(right)) < Decimal(10) ** -places


def test_allocation_items_carry_the_returns_of_their_part(api, admin, mixed_portfolio):
    actor, client, holdings = mixed_portfolio["auth"], mixed_portfolio["client"], mixed_portfolio["holdings"]
    rows = checked(api.get(f"/clients/{client}/reports/allocation", headers=actor))
    items = {(row["dimension"], row["item_code"]): row for row in rows}
    summary = checked(api.get(f"/clients/{client}/reports/portfolio/summary", headers=actor))
    products = {row["account_product_id"]: row
                for row in checked(api.get(f"/clients/{client}/reports/portfolio", headers=actor))}
    europe, mixed, japan = (products[holdings[name]] for name in ("europe", "mixed", "japan"))
    assert summary["gain_3y"] is not None and Decimal(japan["end_value"]) == 0
    # Amounts are split by the holdings' shares: every dimension adds up to the
    # portfolio. A period of N years exists only for an item with N years of
    # history (as for products), so those amounts add up when every item has them.
    for dimension in ("region", "currency", "class", "subclass"):
        part = [row for row in rows if row["dimension"] == dimension]
        for column in AMOUNTS:
            if any(row[column] is None for row in part):
                assert column.endswith("_3y") and dimension in ("class", "subclass"), (dimension, column)
                continue
            total = sum(Decimal(row[column]) for row in part)
            expected = summary["end_value" if column == "value_czk" else column]
            assert same(total, expected), (dimension, column, total, expected)
    assert items[("class", "bonds")]["gain_3y"] is None                  # bonds held since 2024

    # Without region weights the whole portfolio is one item: the same returns as the summary.
    whole = items[("region", "unclassified")]
    for column in RETURNS:
        assert same(whole[column], summary[column]), column

    # An item made of one share of one product has that product's returns;
    # the amounts are the share of the product's amounts.
    bonds = items[("subclass", "bonds_gov_czk")]
    for column in RETURNS:
        assert same(bonds[column], mixed[column]), column
    for column in ("total_gain", "deposits", "initial_value_1y", "gain_1y"):
        assert same(Decimal(bonds[column]), Decimal(mixed[column]) / 2), column

    # The product sold in 2025 keeps its item: no value, its whole gain and
    # return, but nothing in the last year, which ends with the portfolio.
    sold = items[("subclass", "equity_japan")]
    assert (Decimal(sold["value_czk"]), Decimal(sold["weight"]), Decimal(sold["total_gain"])) == (0, 0, 60)
    assert same(sold["xirr"], japan["xirr"]) and same(sold["twr"], japan["twr"])
    assert Decimal(japan["gain_1y"]) == 40                               # the product's own last year
    assert (Decimal(sold["initial_value_1y"]), Decimal(sold["gain_1y"])) == (0, 0)

    # Subclasses name their class, and add up to it.
    assert {(row["item_code"], row["parent_code"]) for row in rows if row["dimension"] == "subclass"} == {
        ("equity_europe", "equity"), ("equity_japan", "equity"), ("bonds_gov_czk", "bonds")}
    assert all(row["parent_code"] is None for row in rows if row["dimension"] != "subclass")
    for column in AMOUNTS:
        equity = sum(Decimal(items[("subclass", code)][column]) for code in ("equity_europe", "equity_japan"))
        assert same(equity, items[("class", "equity")][column]), column
    europe_share = Decimal(europe["total_gain"]) + Decimal(mixed["total_gain"]) / 2
    assert same(items[("subclass", "equity_europe")]["total_gain"], europe_share)

    # The API returns every column of the table.
    with admin.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM public.rpt_client_allocation WHERE client_id = %s", (client,))
        stored = cur.fetchall()
    from app.schemas.reporting import AllocationResponse
    assert set(stored[0]) == set(AllocationResponse.model_fields)
    assert len(stored) == len(rows)
