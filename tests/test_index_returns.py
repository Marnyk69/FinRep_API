"""Download of the index series (worker/index_returns.py): the parser of every
source, the conversions to monthly returns and storing them. There is no
network access in the tests: the downloads are replaced by small files in the
formats of the sources."""
import io
import os
import zipfile
from datetime import date

import psycopg2
import pytest
from openpyxl import Workbook

from worker import index_returns as ir


def french_zip(header, rows):
    text = ("This file was created using the 202609 Bloomberg database.\n"
            "Missing data are indicated by -99.99.\n\n"
            f"{header}\n{rows}\n"
            " Annual Factors: January-December \n"
            f"{header}\n 1991,  10.00,  1.00,  1.00,  5.00\n")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("Europe_3_Factors.csv", text)
    return data.getvalue()


def test_french_market_return_is_the_excess_return_plus_the_riskfree_rate():
    data = french_zip(",Mkt-RF,SMB,HML,RF",
                      "199007,    1.50,    0.10,    0.20,    0.60\n"
                      "199008,  -99.99,    0.00,    0.00,    0.60\n"      # missing month
                      "199009,   -2.00,    0.00,    0.00,    0.50")
    assert ir.parse_french(data) == {date(1990, 7, 1): pytest.approx(0.021), date(1990, 9, 1): pytest.approx(-0.015)}
    # the emerging markets file has five factors; RF is found by its name
    emerging = french_zip(",Mkt-RF,SMB,HML,RMW,CMA,RF", "198907,    3.00,  0.1,  0.1,  0.1,  0.1,    0.70")
    assert ir.parse_french(emerging) == {date(1989, 7, 1): pytest.approx(0.037)}


def test_eurostat_yields_are_read_by_column_name():
    data = ("DATAFLOW,LAST UPDATE,freq,int_rt,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG\n"
            "ESTAT:IRT_LT_MCBY_M(1.0),01/11/26 23:00:00,M,MCBY,CZ,2024-01,4.05,\n"
            "ESTAT:IRT_LT_MCBY_M(1.0),01/11/26 23:00:00,M,MCBY,CZ,2024-02,,:\n"
            "ESTAT:IRT_LT_MCBY_M(1.0),01/11/26 23:00:00,M,MCBY,CZ,2024-03,-0.10,\n").encode()
    assert ir.parse_eurostat(data) == {date(2024, 1, 1): pytest.approx(0.0405), date(2024, 3, 1): pytest.approx(-0.001)}


def test_fred_uses_the_last_observation_of_each_month():
    data = b"observation_date,DGS10\n2024-01-30,4.0\n2024-01-31,4.1\n2024-02-01,.\n2024-02-29,4.2\n2024-03-01,\n"
    assert ir.parse_fred_month_end(data) == {date(2024, 1, 1): pytest.approx(0.041),
                                             date(2024, 2, 1): pytest.approx(0.042)}


def test_cnb_repo_rate_is_averaged_over_the_days_of_the_month():
    data = "PLATNA_OD|CNB_REPO_SAZBA_V_%\n19951208|11,30\n19960115|12,00\n".encode("utf-8-sig")
    rates = ir.parse_cnb_repo(data, today=date(1996, 3, 5))
    # December 1995 is not known from its first day, March 1996 is not complete yet.
    assert list(rates) == [date(1996, 1, 1), date(1996, 2, 1)]
    assert rates[date(1996, 1, 1)] == pytest.approx((14 * 0.113 + 17 * 0.12) / 31)
    assert rates[date(1996, 2, 1)] == pytest.approx(0.12)


def test_worldbank_prices_are_found_by_the_commodity_name():
    book = Workbook()
    sheet = book.active
    sheet.title = "Monthly Prices"
    for row in (["World Bank Commodity Price Data (The Pink Sheet)"], [],
                [None, "Crude oil, average", "Gold", "Silver"],
                [None, "($/bbl)", "($/troy oz)", "($/troy oz)"],
                ["1960M01", 1.63, 35.27, 0.91], ["1960M02", 1.63, "…", 0.92], ["Notes", None, None, None]):
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    assert ir.parse_worldbank(data.getvalue(), "Gold") == {date(1960, 1, 1): 35.27}
    assert ir.parse_worldbank(data.getvalue(), "Silver") == {date(1960, 1, 1): 0.91, date(1960, 2, 1): 0.92}


def test_price_and_money_market_returns():
    prices = {date(2024, 1, 1): 100.0, date(2024, 2, 1): 110.0, date(2024, 4, 1): 121.0}
    assert ir.price_returns(prices) == {date(2024, 2, 1): pytest.approx(0.1)}       # April has no March
    assert ir.rate_returns({date(2024, 1, 1): 0.12}) == {date(2024, 1, 1): pytest.approx(1.12 ** (1 / 12) - 1)}


def par_bond_price(y, coupon, maturity=10):
    periods, rate = 2 * maturity, y / 2
    return sum(coupon / 2 / (1 + rate) ** k for k in range(1, periods + 1)) + 1 / (1 + rate) ** periods


@pytest.mark.parametrize("before,after", [(0.04, 0.04), (0.04, 0.045), (0.07, 0.06), (0.012, 0.009)])
def test_bond_return_follows_swinkels(before, after):
    # Duration and convexity of the closed formulas equal the numerical
    # derivatives of the price of a 10-year par bond with semi-annual coupons.
    h = 1e-5
    price = lambda y: par_bond_price(y, after)
    duration = -(price(after + h) - price(after - h)) / (2 * h)
    convexity = (price(after + h) - 2 * price(after) + price(after - h)) / h ** 2
    change = after - before
    expected = (1 + before) ** (1 / 12) - 1 - duration * change + convexity * change ** 2 / 2
    result = ir.bond_returns({date(2024, 1, 1): before, date(2024, 2, 1): after})
    assert list(result) == [date(2024, 2, 1)] and result[date(2024, 2, 1)] == pytest.approx(expected, rel=1e-6)


def test_bond_return_handles_zero_and_negative_yields():
    flat = ir.bond_returns({date(2020, 1, 1): 0.0, date(2020, 2, 1): 0.0})
    assert flat[date(2020, 2, 1)] == pytest.approx(0.0)
    falling = ir.bond_returns({date(2020, 1, 1): 0.001, date(2020, 2, 1): 0.0, date(2020, 3, 1): -0.005})
    # a yield falling by 0.1 and 0.5 percentage points: roughly +1 % and +5 % (duration about 10)
    assert 0.009 < falling[date(2020, 2, 1)] < 0.011 and 0.045 < falling[date(2020, 3, 1)] < 0.055


def test_every_listed_series_has_a_download(admin):
    with admin.cursor() as cur:
        cur.execute("SELECT code FROM index_series")
        assert {code for (code,) in cur.fetchall()} == set(ir.SERIES)


@pytest.fixture
def owner():
    # the same connection settings as in the worker container
    conn = psycopg2.connect(os.environ["TEST_DATABASE_URL"], options="-c search_path=pg_catalog")
    yield conn
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM public.index_returns")
    conn.close()


def stored(conn, series):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT month, return, loaded_at FROM public.index_returns WHERE series = %s ORDER BY month",
                    (series,))
        return cur.fetchall()


def test_load_stores_complete_months_and_keeps_going_after_a_failure(admin, owner, monkeypatch, capsys):
    with admin.cursor() as cur:
        cur.execute("INSERT INTO index_returns(series, month, return) VALUES ('eurostat_cz_10y', '2020-01-01', 0.005)")

    def broken(today):
        raise ValueError("source is down")

    sources = {"fred_dgs10": lambda today: {date(2026, 9, 1): 0.01, date(2026, 10, 1): 0.02, date(2026, 11, 1): 0.03},
               "eurostat_cz_10y": broken,
               "cnb_repo": lambda today: {}}
    monkeypatch.setattr(ir, "SERIES", sources)
    failed = ir.load(owner, today=date(2026, 11, 14))
    assert "fred_dgs10" not in failed and {"eurostat_cz_10y", "cnb_repo", "french_europe"} <= set(failed)
    assert len(failed) == 10
    output = capsys.readouterr()
    assert "fred_dgs10: 2 months, 2026-09 to 2026-10" in output.out
    assert "eurostat_cz_10y: FAILED - source is down" in output.err
    assert "french_europe: FAILED - no download is defined for this series" in output.err
    # the current month is left out; a failed source keeps its history
    first = stored(owner, "fred_dgs10")
    assert [(month, float(value)) for month, value, _ in first] == [(date(2026, 9, 1), 0.01), (date(2026, 10, 1), 0.02)]
    assert [(month, float(value)) for month, value, _ in stored(owner, "eurostat_cz_10y")] == [(date(2020, 1, 1), 0.005)]

    # A revised value replaces the stored one; an unchanged month keeps its loaded_at.
    sources["fred_dgs10"] = lambda today: {date(2026, 9, 1): 0.011, date(2026, 10, 1): 0.02}
    assert ir.load(owner, codes=["fred_dgs10"], today=date(2026, 11, 14)) == []
    second = stored(owner, "fred_dgs10")
    assert float(second[0][1]) == 0.011 and second[0][2] > first[0][2]
    assert second[1] == first[1]
