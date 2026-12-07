"""Edge cases of the XIRR calculation (sql/calc.sql) and of the data it is
built from: the solver, the choice of the start and the end of a holding,
exchange rates, short periods, warnings and the input rules in the database.
Each test runs in a transaction that is rolled back, so the shared test data
stay unchanged."""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import psycopg2
import pytest

DIVIDEND, FEE, FINAL = "test-dividend", "test-fee", "test-final"
ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def rolled_back(admin):
    with admin.cursor() as cur:
        cur.execute("BEGIN")
        try:
            cur.execute("""INSERT INTO flow_types(code, name, direction)
                           VALUES (%s, 'Dividend', 'income'), (%s, 'Fee', 'none'),
                                  (%s, 'Final withdrawal', 'final_withdrawal')""", (DIVIDEND, FEE, FINAL))
            yield cur
        finally:
            cur.execute("ROLLBACK")


def xirr(cur, dates, amounts):
    cur.execute("SELECT xirr(%s::date[], %s::numeric[])", (dates, amounts))
    value = cur.fetchone()[0]
    return None if value is None else round(float(value), 4)


def holding(cur, valuations=(), flows=(), takeover=None, end_date=None, product=2):
    """valuations: (day, value[, currency]); flows: (day, type code, value[, currency])."""
    cur.execute("""INSERT INTO account_products(account_id, product_id, currency_code,
                                                takeover_date, takeover_value, end_date)
                   VALUES (1, %s, 'CZK', %s, %s, %s) RETURNING id""",
                (product, *(takeover or (None, None)), end_date))
    ap = cur.fetchone()[0]
    for day, value, *currency in valuations:
        cur.execute("""INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value)
                       VALUES (%s, %s, %s, %s)""", (ap, (currency or ["CZK"])[0], day, value))
    for day, code, value, *currency in flows:
        cur.execute("""INSERT INTO account_product_flows(account_product_id, currency_code, flow_type_id, flow_date, value)
                       SELECT %s, %s, id, %s, %s FROM flow_types WHERE code = %s""",
                    (ap, (currency or ["CZK"])[0], day, value, code))
    return ap


def metrics(cur, ap, as_of="2026-06-30"):
    cur.execute("""SELECT start_date::text, end_value_date::text, initial_value, deposits, withdrawals,
                          end_value, round(xirr, 4), round(xirr_1y, 4), round(twr, 4), twr_annualized
                   FROM calc_account_product_metrics(%s, %s, 'CZK')""", (ap, as_of))
    row = cur.fetchone()
    if row is None:
        return None
    keys = ("start", "end", "initial", "deposits", "withdrawals", "end_value", "xirr", "xirr_1y", "twr",
            "twr_annualized")
    return dict(zip(keys, row))


def issues(cur, ap, as_of="2026-06-30"):
    cur.execute("CALL refresh_metrics(%s, 'CZK')", (as_of,))
    cur.execute("""SELECT severity, issue, detail FROM account_product_issues
                   WHERE account_product_id = %s ORDER BY issue""", (ap,))
    return cur.fetchall()


Y = ["2025-01-01", "2026-01-01", "2027-01-01"]


# ------------------------------------------------------------------ solver
def test_solver_basic_results_match_the_definition(admin):
    with rolled_back(admin) as cur:
        assert xirr(cur, Y[:2], [-100, 110]) == 0.1
        assert xirr(cur, Y[:2], [-100, 90]) == -0.1
        assert xirr(cur, Y[:2], [-100, 100]) == 0
        # scaling the amounts and the order of the flows do not matter
        assert xirr(cur, Y[:2], [-1e6, 1.1e6]) == 0.1
        assert xirr(cur, Y, [-100, -50, 180]) == xirr(cur, [Y[2], Y[0], Y[1]], [180, -100, -50]) == 0.1147
        # several flows on one day are added up
        assert xirr(cur, [Y[0], Y[0], Y[1]], [-50, -50, 110]) == 0.1
        # ten years of daily flows
        days = [f"2016-01-{d:02d}" for d in range(1, 32)]
        assert xirr(cur, days + ["2026-01-01"], [-10] * 31 + [1000]) is not None


def test_solver_edge_cases(admin):
    with rolled_back(admin) as cur:
        assert xirr(cur, Y[:2], [-100, 0]) == -1                   # nothing came back: -100 %
        assert xirr(cur, Y[:2], [100, 110]) is None                # nothing was invested
        assert xirr(cur, [Y[0], Y[0]], [-100, 105]) is None        # no time passed
        assert xirr(cur, Y[:2], [-100]) is None                    # arrays of different length
        assert xirr(cur, Y[:1], [-100]) is None                    # one flow
        assert xirr(cur, Y, [-100, 50, -100]) is None              # no rate solves it
        # two roots (10 % and 20 %): the one Newton reaches from 10 %, like Excel
        assert xirr(cur, Y, [-100, 230, -132]) == 0.1
        # roots at -80 % and -70 % with the same sign at both ends of the
        # range: the earlier solver gave NULL
        assert xirr(cur, Y, [50, -25, 3]) in (-0.8, -0.7)
        # ranges the earlier solver refused: -99.5 % p.a., +1 % in one day, 30 years
        assert xirr(cur, Y[:2], [-100, 0.5]) == -0.995
        assert xirr(cur, ["2025-01-01", "2025-01-02"], [-100, 101]) == round(1.01 ** 365 - 1, 4)
        assert xirr(cur, ["1996-01-01", "2026-01-01"], [-100, 1745]) == round(17.45 ** (365 / 10958) - 1, 4)


# -------------------------------------------------------- start of tracking
def test_valuation_on_the_day_of_the_first_flow_is_the_start(admin):
    with rolled_back(admin) as cur:
        # 200 at the end of the day includes the deposit of 100 made that day
        ap = holding(cur, [("2025-01-01", 200), ("2026-01-01", 220)], [("2025-01-01", "deposit", 100)])
        m = metrics(cur, ap)
        assert (m["start"], m["initial"], m["deposits"], m["xirr"]) == ("2025-01-01", 100, 100, Decimal("0.1"))
        # a fresh purchase valued that day: start value 0, as before
        ap = holding(cur, [("2025-01-01", 100), ("2026-01-01", 110)], [("2025-01-01", "deposit", 100)])
        assert (metrics(cur, ap)["initial"], metrics(cur, ap)["xirr"]) == (0, Decimal("0.1"))


def test_valuations_before_the_first_flow_are_kept(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2020-01-01", 100), ("2023-01-01", 133.1), ("2026-01-01", 300)],
                     [("2024-01-01", "deposit", 100)])
        m = metrics(cur, ap)
        assert (m["start"], m["initial"]) == ("2020-01-01", 100)
        # same holding without the deposit starts on the same day
        ap = holding(cur, [("2020-01-01", 100), ("2023-01-01", 133.1)])
        assert metrics(cur, ap)["start"] == "2020-01-01"


def test_takeover_value_is_the_start(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2026-01-01", 1100)], takeover=("2025-01-01", 1000))
        m = metrics(cur, ap)
        assert (m["start"], m["initial"], m["xirr"]) == ("2025-01-01", 1000, Decimal("0.1"))


# ------------------------------------------------------------ end of tracking
def test_flows_after_the_last_valuation_wait_for_the_next_one(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2026-01-01", 110)],
                     [("2025-01-01", "deposit", 100), ("2026-03-01", "deposit", 50)])
        m = metrics(cur, ap)
        assert (m["end"], m["deposits"], m["xirr"]) == ("2026-01-01", 100, Decimal("0.1"))


def test_the_final_withdrawal_ends_the_holding(admin):
    with rolled_back(admin) as cur:
        # sold on 1 January, the money arrived on 5 January
        ap = holding(cur, [], [("2025-01-01", "deposit", 100), ("2026-01-05", FINAL, 110)],
                     end_date="2026-01-01")
        m = metrics(cur, ap)
        assert (m["end"], m["withdrawals"], m["end_value"]) == ("2026-01-05", 110, 0)
        assert m["xirr"] == Decimal("0.0989")                      # 110 / 100 over 369 days
        assert issues(cur, ap) == []
        # the final withdrawal closes the holding even without end_date;
        # a valuation entered after it is not used
        ap = holding(cur, [("2025-07-01", 105), ("2026-03-01", 50)],
                     [("2025-01-01", "deposit", 100), ("2026-01-01", FINAL, 107)])
        m = metrics(cur, ap)
        assert (m["end"], m["withdrawals"], m["end_value"], m["xirr"]) == ("2026-01-01", 107, 0, Decimal("0.07"))
        # a sale at a loss after the last valuation: the real proceeds count
        ap = holding(cur, [("2025-07-01", 105)],
                     [("2025-01-01", "deposit", 100), ("2026-01-01", FINAL, 97)], end_date="2026-01-01")
        m = metrics(cur, ap)
        assert (m["withdrawals"], m["xirr"]) == (97, Decimal("-0.03"))
        assert issues(cur, ap) == []


def test_closed_holding_without_a_final_withdrawal_gets_an_estimate(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2025-07-01", 105)], [("2025-01-01", "deposit", 100)], end_date="2026-01-01")
        m = metrics(cur, ap)
        # the remaining value is withdrawn on the closing day: 0 % after the last valuation
        assert (m["end"], m["withdrawals"], m["end_value"]) == ("2026-01-01", 105, 0)
        assert m["xirr"] == Decimal("0.05")
        assert issues(cur, ap) == [("warning", "artificial_withdrawal",
                                    "chybí závěrečný výběr, dosazen výběr zbývající hodnoty 105.00 CZK "
                                    "k 2026-01-01 (celá držba)")]
        # the same sale at a loss entered as an ordinary withdrawal: the
        # estimate (8 left) replaces the loss, hence the warning
        ap = holding(cur, [("2025-07-01", 105)],
                     [("2025-01-01", "deposit", 100), ("2026-01-01", "withdrawal", 97)], end_date="2026-01-01")
        assert metrics(cur, ap)["withdrawals"] == 105
        assert [row[1] for row in issues(cur, ap)] == ["artificial_withdrawal"]
        # everything already withdrawn: nothing is estimated
        ap = holding(cur, [], [("2025-01-01", "deposit", 100), ("2026-01-01", "withdrawal", 110)],
                     end_date="2026-01-01")
        assert (metrics(cur, ap)["xirr"], issues(cur, ap)) == (Decimal("0.1"), [])
        # without any valuation nothing is known about the value: not calculated
        ap = holding(cur, [], [("2025-01-01", "deposit", 100)], end_date="2026-01-01")
        assert metrics(cur, ap) is None
        assert issues(cur, ap) == [("error", "missing_withdrawal", None)]


def test_total_loss_is_minus_one_hundred_percent(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2026-01-01", 0)], [("2025-01-01", "deposit", 100)])
        assert metrics(cur, ap)["xirr"] == -1


def test_holdings_that_cannot_be_calculated(admin):
    with rolled_back(admin) as cur:
        empty = holding(cur)
        flows_only = holding(cur, [], [("2025-01-01", "deposit", 100)])
        assert metrics(cur, empty) is None and metrics(cur, flows_only) is None
        assert issues(cur, empty) == [("error", "no_data", None)]
        assert issues(cur, flows_only) == [("error", "no_valuation", None)]


# --------------------------------------------------------------- exchange rates
def test_rates_are_needed_only_for_what_the_calculation_uses(admin):
    with rolled_back(admin) as cur:
        cur.execute("INSERT INTO currencies(code, name) VALUES ('USD', 'Dolar')")       # no rate at all
        # a deposit in USD after the last valuation is not used yet
        ap = holding(cur, [("2026-01-01", 110)],
                     [("2025-01-01", "deposit", 100), ("2026-02-01", "deposit", 10, "USD")])
        assert metrics(cur, ap)["xirr"] == Decimal("0.1")
        # a valuation in USD after the closing day is not used either
        ap = holding(cur, [("2026-03-01", 1, "USD")],
                     [("2025-01-01", "deposit", 100), ("2026-01-01", "withdrawal", 110)], end_date="2026-01-01")
        assert metrics(cur, ap)["xirr"] == Decimal("0.1")
        # a used valuation without a rate: not calculated
        ap = holding(cur, [("2026-01-01", 5, "USD")], [("2025-01-01", "deposit", 100)])
        assert metrics(cur, ap) is None
        assert issues(cur, ap) == [("error", "missing_rate", None)]


# ---------------------------------------------------------------- short periods
def test_periods_under_a_year_are_not_annualized(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2026-01-11", 105)], [("2026-01-01", "deposit", 100)])
        m = metrics(cur, ap)
        assert (m["xirr"], m["twr"], m["twr_annualized"]) == (Decimal("0.05"), Decimal("0.05"), None)
        # one day is enough as well (the earlier solver gave NULL)
        ap = holding(cur, [("2026-01-02", 110)], [("2026-01-01", "deposit", 100)])
        assert metrics(cur, ap)["xirr"] == Decimal("0.1")
        # the result comes straight from the growth over the period: +1000 %
        # in one day works although the rate per year cannot be represented
        ap = holding(cur, [("2026-01-02", 1100)], [("2026-01-01", "deposit", 100)])
        assert metrics(cur, ap)["xirr"] == 10
        assert xirr(cur, ["2026-01-01", "2026-01-02"], [-100, 1100]) is None
        # from one year on the rate is per year
        ap = holding(cur, [("2026-07-01", 121)], [("2024-07-01", "deposit", 100)])
        assert metrics(cur, ap, "2026-07-01")["xirr"] == Decimal("0.1")


# ------------------------------------------------------------------- flow types
def test_flow_types_enter_by_their_direction(admin):
    with rolled_back(admin) as cur:
        # a fee already deducted inside the valuation is not a flow of the investor
        ap = holding(cur, [("2026-01-01", 105)],
                     [("2025-01-01", "deposit", 100), ("2025-06-01", FEE, -5)])
        assert metrics(cur, ap)["xirr"] == Decimal("0.05")
        # a dividend paid out is income of the investor
        ap = holding(cur, [("2026-01-01", 105)],
                     [("2025-01-01", "deposit", 100), ("2025-07-01", DIVIDEND, 5)])
        assert metrics(cur, ap)["xirr"] == Decimal("0.1025")


# --------------------------------------------------------------------- warnings
def test_warnings_for_suspicious_data(admin):
    with rolled_back(admin) as cur:
        before_takeover = holding(cur, [("2026-01-01", 1150)], [("2025-01-01", "deposit", 100)],
                                  takeover=("2025-06-01", 1000))
        cur.execute("UPDATE products SET distribution_frequency = 0 WHERE id = 2")
        accumulating = holding(cur, [("2026-01-01", 110)],
                               [("2025-01-01", "deposit", 100), ("2025-07-01", DIVIDEND, 5)])
        no_root = holding(cur, [("2026-01-01", 0)],
                          [("2024-01-01", "deposit", 100), ("2025-01-01", "withdrawal", 50),
                           ("2026-01-01", "deposit", 100)])
        assert issues(cur, before_takeover) == [
            ("warning", "flows_before_takeover", "toky před převzetím 2025-06-01: 1")]
        assert issues(cur, accumulating) == [
            ("warning", "income_on_accumulating", "výnosy u akumulačního produktu: 1")]
        assert issues(cur, no_root) == [("warning", "xirr_not_found", "období: celé")]
        # the warnings reach the output for BI; only errors count as skipped holdings
        cur.execute("""SELECT severity, issue FROM rpt_calc_issues
                       WHERE account_product_id = ANY (%s) ORDER BY account_product_id""",
                    ([before_takeover, accumulating, no_root],))
        assert cur.fetchall() == [("warning", "flows_before_takeover"), ("warning", "income_on_accumulating"),
                                  ("warning", "xirr_not_found")]
        cur.execute("""SELECT count(*) FROM rpt_portfolio_products
                       WHERE account_product_id = ANY (%s) AND currency_code = 'CZK'""",
                    ([before_takeover, accumulating, no_root],))
        assert cur.fetchone()[0] == 3


def twr_periods(cur, ap, as_of="2026-06-30"):
    cur.execute("""SELECT round(twr, 4), round(twr_1y, 4), round(twr_3y, 4), round(twr_5y, 4), twr_gap,
                          round(xirr, 4) IS NOT NULL
                   FROM calc_account_product_metrics(%s, %s, 'CZK')""", (ap, as_of))
    return cur.fetchone()


def test_a_stretch_twr_cannot_evaluate_leaves_out_the_periods_containing_it(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2021-01-01", 1000), ("2021-06-30", 0), ("2021-12-31", 490), ("2025-06-30", 539),
                           ("2026-06-30", 592.9)],
                     [("2021-03-01", "withdrawal", 1000), ("2021-12-31", "deposit", 500)])
        gap = "úseky bez vyhodnocení: 2021-06-30 až 2021-12-31; TWR chybí za období: celé, 5 let"
        assert twr_periods(cur, ap) == (None, Decimal("0.1"), Decimal("0.21"), None, gap, True)
        assert issues(cur, ap) == [("warning", "twr_gap", gap)]
        cur.execute("""SELECT value_date::text, twr, drawdown FROM calc_timeseries(ARRAY(
                           SELECT e FROM account_product_events(%s, '2026-06-30', 'CZK') e))""", (ap,))
        assert cur.fetchall() == [("2021-01-01", 0, 0), ("2021-06-30", 0, 0), ("2021-12-31", None, None),
                                  ("2025-06-30", None, None), ("2026-06-30", None, None)]


def test_the_portfolio_states_its_own_gap(admin):
    with rolled_back(admin) as cur:
        cur.execute("INSERT INTO clients(advisor_id, first_name, last_name) VALUES (1, 'Gap', 'Portfolio') RETURNING id")
        client = cur.fetchone()[0]
        cur.execute("INSERT INTO accounts(advisor_id, account_number, currency_code, institution_id) "
                    "VALUES (1, 'gap', 'CZK', 2) RETURNING id")
        account = cur.fetchone()[0]
        cur.execute("INSERT INTO account_ownership(account_id, client_id) VALUES (%s, %s)", (account, client))
        cur.execute("UPDATE account_products SET is_in_portfolio = false WHERE account_id = 1")
        first = holding(cur, [("2021-01-01", 1000), ("2021-12-31", 100), ("2025-06-30", 110), ("2026-06-30", 121)],
                        [("2021-07-01", "withdrawal", 1200)])
        second = holding(cur, [(day, 50) for day in ("2021-01-01", "2021-06-30", "2021-12-31", "2025-06-30",
                                                     "2026-06-30")])
        cur.execute("UPDATE account_products SET account_id = %s WHERE id IN (%s, %s)", (account, first, second))
        assert "twr_gap" not in {issue for _, issue, _ in issues(cur, first) + issues(cur, second)}
        assert twr_periods(cur, first)[0] is not None
        cur.execute("SELECT round(twr, 4), round(twr_1y, 4), round(twr_3y, 4), twr_5y, twr_gap "
                    "FROM rpt_portfolio_summary WHERE client_id = %s AND currency_code = 'CZK'", (client,))
        assert cur.fetchone() == (None, Decimal("0.0688"), Decimal("0.14"), None,
                                  "úseky bez vyhodnocení: 2021-06-30 až 2021-12-31; TWR chybí za období: celé, 5 let")
        cur.execute("SELECT value_date::text, twr, drawdown FROM rpt_portfolio_timeseries "
                    "WHERE client_id = %s AND value_date >= '2021-06-30' ORDER BY value_date", (client,))
        assert cur.fetchall()[:2] == [("2021-06-30", 0, 0), ("2021-12-31", None, None)]
        cur.execute("SELECT count(*) FROM rpt_client_allocation WHERE client_id = %s AND twr IS NULL "
                    "AND twr_gap IS NOT NULL", (client,))
        allocated = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM rpt_client_allocation WHERE client_id = %s", (client,))
        assert allocated == cur.fetchone()[0]


def test_an_older_database_gets_the_twr_gap_warning(admin):
    old_codes = ("'artificial_withdrawal', 'flows_before_takeover', 'income_on_accumulating', 'xirr_not_found'")
    with admin.cursor() as cur:
        cur.execute(f"""ALTER TABLE account_product_issues
            DROP CONSTRAINT account_product_issues_issue_check,
            ADD CONSTRAINT account_product_issues_issue_check CHECK (issue IN (
                'no_data', 'no_valuation', 'missing_rate', 'missing_withdrawal', 'not_calculable', {old_codes})),
            DROP COLUMN severity,
            ADD COLUMN severity TEXT GENERATED ALWAYS AS (
                CASE WHEN issue IN ({old_codes}) THEN 'warning' ELSE 'error' END) STORED""")
        cur.execute((ROOT / "sql/reporting.sql").read_text(encoding="utf-8-sig"))
    with rolled_back(admin) as cur:
        cur.execute("""INSERT INTO account_product_issues(account_product_id, advisor_id, currency_code, as_of_date,
                                                          issue, detail)
                       VALUES (1, 1, 'CZK', '2026-06-30', 'twr_gap', 'x') RETURNING severity""")
        assert cur.fetchone()[0] == "warning"


def test_a_stretch_without_capital_and_without_gain_is_not_a_gap(admin):
    with rolled_back(admin) as cur:
        ap = holding(cur, [("2024-01-01", 1000), ("2024-06-30", 0), ("2025-01-02", 500), ("2026-06-30", 550)],
                     [("2024-03-01", "withdrawal", 1000), ("2025-01-02", "deposit", 500)])
        assert twr_periods(cur, ap)[0] == Decimal("0.1") and twr_periods(cur, ap)[4] is None
        assert issues(cur, ap) == []
        cur.execute("""SELECT round(twr, 4), twr_gap FROM calc_returns_wide(ARRAY[
                           (1, '2024-01-01', 'start', 1000), (1, '2024-06-30', 'withdrawal', 1050),
                           (1, '2024-06-30', 'end', 0),
                           (2, '2025-01-02', 'start', 500), (2, '2026-06-30', 'valuation', 550)]::holding_event[])""")
        assert cur.fetchone() == (Decimal("0.155"), None)


# ------------------------------------------------------------ database rules
@pytest.mark.parametrize("statement", [
    "INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value) "
    "VALUES (1, 'CZK', '2026-01-01', -1)",
    "INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value) "
    "VALUES (1, 'CZK', '2026-01-01', 'NaN')",
    "INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value) "
    "VALUES (1, 'CZK', '1899-12-31', 1)",
    "INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value) "
    "VALUES (1, 'CZK', CURRENT_DATE + 2, 1)",
    "INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value) "
    "VALUES (1, 'CZK', '-infinity', 1)",
    "INSERT INTO account_product_flows(account_product_id, currency_code, flow_type_id, flow_date, value) "
    "VALUES (1, 'CZK', 1, '2026-01-01', -100)",
    "INSERT INTO account_product_flows(account_product_id, currency_code, flow_type_id, flow_date, value) "
    "VALUES (1, 'CZK', 1, '2026-01-01', 1e24)",
    "UPDATE account_products SET end_date = '2201-01-01' WHERE id = 1",
    "INSERT INTO exchange_rates(currency_code, rate_date, rate) VALUES ('EUR', '2026-02-02', 'NaN')",
    "UPDATE assets SET purchase_value = -1 WHERE id = 1",
    "UPDATE liabilities SET start_date = '2026-01-01', maturity_date = '2025-01-01' WHERE id = 1",
    "UPDATE liabilities SET interest_rate = -0.01 WHERE id = 1",
])
def test_the_database_refuses_what_the_api_refuses(admin, statement):
    with rolled_back(admin) as cur:
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute(statement)


def test_negative_amounts_stay_allowed_for_types_outside_the_calculation(admin):
    with rolled_back(admin) as cur:
        cur.execute("""INSERT INTO account_product_flows(account_product_id, currency_code, flow_type_id, flow_date, value)
                       SELECT 1, 'CZK', id, '2026-01-01', -5 FROM flow_types WHERE code = %s""", (FEE,))
        # such a type cannot be moved into the calculation while it has negative flows
        cur.execute("SAVEPOINT s")
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute("UPDATE flow_types SET direction = 'withdrawal' WHERE code = %s", (FEE,))
        cur.execute("ROLLBACK TO SAVEPOINT s")
        cur.execute("UPDATE flow_types SET name = 'Fee (renamed)' WHERE code = %s", (FEE,))
