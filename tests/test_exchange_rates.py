"""Daily ČNB exchange rates (worker/exchange_rates.py and the schedule in
worker/main.py) and the limit on the age of a rate in the conversion
(czk_rate in sql/calc.sql). There is no network access in the tests: the
downloads are replaced by small files in the format of the ČNB yearly file."""
import asyncio
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg2
import pytest

from worker import exchange_rates as fx
from worker import main as worker_main

ROOT = Path(__file__).resolve().parents[1]


def year_file(*blocks):
    """A ČNB yearly file: (header columns, rows) blocks; a new header when the currencies change."""
    lines = []
    for columns, rows in blocks:
        lines.append("Datum|" + "|".join(columns))
        lines += [day + "|" + "|".join(values) for day, *values in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


FILE_2025 = year_file(
    (["1 AUD", "1 EUR", "100 JPY", "1 USD"], [
        ("30.12.2025", "15,020", "25,200", "15,450", "24,300"),
        ("31.12.2025", "15,100", "25,150", "15,500", "24,350")]))
FILE_2026 = year_file(
    (["1 EUR", "100 JPY", "1 USD"], [
        ("02.01.2026", "24,195", "13,226", "20,742")]),
    (["1 EUR", "1 USD"], [                                   # JPY no longer quoted from this day
        ("05.01.2026", "24,200", "", ),
        ("06.01.2026", "24,250", "20,800")]))


def test_yearly_file_is_parsed_per_unit_with_every_header():
    days = fx.parse_cnb_year(FILE_2026)
    assert days[date(2026, 1, 2)] == {"EUR": Decimal("24.195"), "JPY": Decimal("0.13226"), "USD": Decimal("20.742")}
    assert days[date(2026, 1, 5)] == {"EUR": Decimal("24.200")}            # an empty cell is no rate
    assert days[date(2026, 1, 6)] == {"EUR": Decimal("24.250"), "USD": Decimal("20.800")}
    # a separator at the end of a line, as in the example of the ČNB
    assert fx.parse_cnb_year(b"Datum|1 EUR|\n02.01.2026|24,195|\n") == {date(2026, 1, 2): {"EUR": Decimal("24.195")}}
    with pytest.raises(ValueError):
        fx.parse_cnb_year(b"Datum|1 EUR\n02.01.2026|0\n")


def test_rates_are_stored_as_on_the_cnb_list():
    rows = {(code, day): rate for code, day, rate in fx.rate_rows(fx.parse_cnb_year(FILE_2026), ["EUR", "USD", "JPY"])}
    day = date(2026, 1, 2)
    # CZK for 1 unit, the ČNB value itself; 100 JPY divided by 100
    assert (rows[("EUR", day)], rows[("USD", day)], rows[("JPY", day)]) == (
        Decimal("24.195"), Decimal("20.742"), Decimal("0.13226"))
    assert ("JPY", date(2026, 1, 6)) not in rows                            # no longer quoted
    assert fx.rate_rows(fx.parse_cnb_year(FILE_2026), ["USD"]) == [
        ("USD", date(2026, 1, 2), Decimal("20.742")), ("USD", date(2026, 1, 6), Decimal("20.800"))]


@pytest.fixture
def owner(admin):
    # the same connection settings as in the worker container
    with admin.cursor() as cur:
        cur.execute("INSERT INTO currencies(code, name) VALUES ('USD', 'Dollar'), ('JPY', 'Yen'), ('XAU', 'Gold')")
    conn = psycopg2.connect(os.environ["TEST_DATABASE_URL"], options="-c search_path=pg_catalog")
    yield conn
    conn.close()
    with admin.cursor() as cur:
        cur.execute("DELETE FROM exchange_rates WHERE source = 'ČNB' OR currency_code IN ('USD', 'JPY', 'XAU')")
        cur.execute("DELETE FROM currencies WHERE code IN ('USD', 'JPY', 'XAU')")


def stored(conn):
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT currency_code, rate_date, rate, source FROM public.exchange_rates
                       ORDER BY 1, 2""")
        return cur.fetchall()


def test_load_downloads_the_history_once_then_only_the_current_year(owner, monkeypatch, capsys):
    files = {2024: None, 2025: FILE_2025, 2026: FILE_2026}
    asked = []

    def download(url):
        year = int(url.rsplit("=", 1)[1])
        asked.append(year)
        if files[year] is None:
            raise OSError("HTTP Error 503")
        return files[year]

    monkeypatch.setattr(fx, "download", download)
    monkeypatch.setattr(fx.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(fx, "FROM_YEAR", 2024)
    with owner, owner.cursor() as cur:                       # a rate entered by hand stays
        cur.execute("""INSERT INTO public.exchange_rates(currency_code, rate_date, rate, source)
                       VALUES ('USD', '2026-01-02', 1.2, 'ručně')""")

    # First run: the current year tells what the ČNB quotes, then the history.
    assert fx.load(owner, today=date(2026, 1, 6)) == [2024]  # a failed year does not stop the others
    assert asked == [2026, 2024, 2025]
    output = capsys.readouterr()
    assert "exchange rates 2024: FAILED - HTTP Error 503" in output.err
    assert "the ČNB does not quote XAU" in output.err
    rates = {(code, day): (rate, source) for code, day, rate, source in stored(owner)}
    assert rates[("EUR", date(2025, 12, 30))] == (Decimal("25.200"), "ČNB")
    assert rates[("EUR", date(2026, 1, 1))] == (Decimal("25"), None)          # the seed, entered by hand
    assert rates[("USD", date(2026, 1, 2))] == (Decimal("1.2"), "ručně")
    assert rates[("USD", date(2026, 1, 6))] == (Decimal("20.800"), "ČNB")
    assert rates[("JPY", date(2025, 12, 31))] == (Decimal("0.155"), "ČNB")   # 15,500 Kč for 100 JPY
    assert not any(code in ("CZK", "XAU") for code, _ in rates)

    # Next day: one file, a corrected rate replaces the stored one.
    asked.clear()
    files[2026] = FILE_2026.replace(b"24,250", b"24,260")
    assert fx.load(owner, today=date(2026, 1, 7)) == []
    assert asked == [2026]
    assert {(code, day): rate for code, day, rate, _ in stored(owner)}[("EUR", date(2026, 1, 6))] == Decimal("24.26")

    # Early in January the new year may still be empty; that is no failure.
    asked.clear()
    files[2027] = b"Datum|1 EUR\n"
    assert fx.load(owner, today=date(2027, 1, 2)) == []
    assert asked == [2027, 2026]
    files[2027] = b"<html>error</html>"
    assert fx.load(owner, today=date(2027, 1, 20)) == [2027]                  # later it is


def test_conversion_uses_a_rate_at_most_seven_days_old(admin):
    # The seed has 1 EUR = 25 CZK on 2026-01-01 only.
    with admin.cursor() as cur:
        for day, expected in (("2026-01-01", 250), ("2026-01-08", 250), ("2026-01-09", None), ("2025-12-31", None)):
            cur.execute("SELECT convert_amount(10, 'EUR', 'CZK', %s)", (day,))
            value = cur.fetchone()[0]
            assert (value if value is None else int(value)) == expected, day
        cur.execute("SELECT convert_amount(250, 'CZK', 'EUR', '2026-01-03')")  # and back
        assert cur.fetchone()[0] == 10
        cur.execute("SELECT convert_amount(10, 'CZK', 'CZK', '1990-01-01')")  # the same currency needs no rate
        assert cur.fetchone()[0] == 10
        # Between two foreign currencies through the koruna.
        cur.execute("INSERT INTO currencies(code, name) VALUES ('USD', 'Dollar')")
        try:
            cur.execute("INSERT INTO exchange_rates(currency_code, rate_date, rate) VALUES ('USD', '2026-01-02', 20)")
            cur.execute("SELECT convert_amount(8, 'EUR', 'USD', '2026-01-02')")
            assert cur.fetchone()[0] == 10                                   # 8 × 25 Kč / 20 Kč
        finally:
            cur.execute("DELETE FROM exchange_rates WHERE currency_code = 'USD'")
            cur.execute("DELETE FROM currencies WHERE code = 'USD'")


def test_the_koruna_has_no_rate(api, headers, admin):
    # CZK is the base: neither the API nor the database accepts a rate for it.
    response = api.put("/currencies/CZK/exchange-rates/2026-01-02", headers=headers(3), json={"rate": "1"})
    assert response.status_code == 422 and "base currency" in response.text
    with admin.cursor() as cur:
        with pytest.raises(psycopg2.errors.CheckViolation):
            cur.execute("INSERT INTO exchange_rates(currency_code, rate_date, rate) VALUES ('CZK', '2026-01-02', 1)")


def test_rates_against_the_euro_are_converted_once(admin):
    # An older database: rates against the euro and no constraint yet. Running
    # calc.sql converts them to the koruna once (the second run changes nothing).
    calc = (ROOT / "sql/calc.sql").read_text(encoding="utf-8-sig")
    with admin.cursor() as cur:
        cur.execute("SELECT currency_code, rate_date, rate, source FROM exchange_rates")
        kept = cur.fetchall()
        cur.execute("INSERT INTO currencies(code, name) VALUES ('USD', 'Dollar'), ('GBP', 'Pound')")
        try:
            cur.execute("ALTER TABLE exchange_rates DROP CONSTRAINT exchange_rates_not_base")
            cur.execute("DELETE FROM exchange_rates")
            cur.execute("""INSERT INTO exchange_rates(currency_code, rate_date, rate, source) VALUES
                ('CZK', '2026-01-01', 25, 'ručně'), ('CZK', '2026-03-02', 24.5, NULL),
                ('USD', '2026-01-01', 1.25, 'ručně'), ('USD', '2026-01-05', 1.2, NULL),
                ('GBP', '2026-02-01', 0.85, NULL)""")           # no CZK rate in the 7 days before
            cur.execute(calc)
            cur.execute("SELECT currency_code, rate_date, rate, source FROM exchange_rates ORDER BY 1, 2")
            converted = [(code, str(day), rate, source) for code, day, rate, source in cur.fetchall()]
            assert converted == [
                ("EUR", "2026-01-01", Decimal("25"), "ručně"),
                ("EUR", "2026-03-02", Decimal("24.5"), None),
                ("USD", "2026-01-01", Decimal("20.0000000000"), "ručně"),       # 25 / 1.25
                ("USD", "2026-01-05", Decimal("20.8333333333"), None)]          # 25 (4 days old) / 1.2
            cur.execute(calc)
            cur.execute("SELECT count(*) FROM exchange_rates")
            assert cur.fetchone()[0] == 4
        finally:
            cur.execute("DELETE FROM exchange_rates")
            cur.executemany("INSERT INTO exchange_rates(currency_code, rate_date, rate, source) VALUES (%s, %s, %s, %s)",
                            kept)
            cur.execute("DELETE FROM currencies WHERE code IN ('USD', 'GBP')")
            cur.execute("""SELECT count(*) FROM pg_constraint WHERE conname = 'exchange_rates_not_base'""")
            assert cur.fetchone()[0] == 1


def test_a_stale_rate_shows_up_as_missing_rate(admin):
    # A holding in EUR valued long after the last rate is not converted with that rate.
    with admin.cursor() as cur:
        cur.execute("BEGIN")
        try:
            cur.execute("""INSERT INTO account_products(account_id, product_id, currency_code)
                           VALUES (1, 1, 'EUR') RETURNING id""")
            holding = cur.fetchone()[0]
            cur.execute("""INSERT INTO account_product_valuations(account_product_id, currency_code, valuation_date, value)
                           VALUES (%s, 'EUR', '2026-01-05', 100), (%s, 'EUR', '2026-09-30', 120)""", (holding, holding))
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
            cur.execute("SELECT issue FROM account_product_issues WHERE account_product_id = %s", (holding,))
            assert cur.fetchone()[0] == "missing_rate"
            # With a current rate it is calculated.
            cur.execute("INSERT INTO exchange_rates(currency_code, rate_date, rate) VALUES ('EUR', '2026-09-29', 24.5)")
            cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
            cur.execute("SELECT end_value FROM account_product_metrics WHERE account_product_id = %s", (holding,))
            assert cur.fetchone()[0] == Decimal("2940")                       # 120 EUR × 24.5
        finally:
            cur.execute("ROLLBACK")


def test_the_worker_loads_the_rates_every_day(monkeypatch):
    now = datetime(2026, 11, 16, 13, 30, tzinfo=timezone.utc)
    assert worker_main.seconds_until(14, now) == 30 * 60
    assert worker_main.seconds_until(14, now.replace(hour=14, minute=0)) == 24 * 3600
    assert worker_main.seconds_until(14, now.replace(hour=15)) == 22.5 * 3600

    results, waits = [[], [2026], RuntimeError("database restarting")], []
    monkeypatch.setattr(worker_main, "load_rates", lambda url: (_ for _ in ()).throw(results[0])
                        if isinstance(results[0], Exception) else results[0])

    async def sleep(seconds):
        waits.append(seconds)
        results.pop(0)
        if not results:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker_main.keep_rates_current("db", 14, sleep=sleep))
    # loaded at start and then waits for the next day; after a failure again in an hour
    assert 0 < waits[0] <= 24 * 3600 and waits[1:] == [worker_main.RATES_RETRY_SECONDS] * 2
