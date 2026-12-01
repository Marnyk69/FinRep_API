"""Daily exchange rates of the ČNB, stored in public.exchange_rates.

The worker loads them by itself when it starts and then every day after the
ČNB publishes them (worker/main.py). By hand, e.g. to load the history at once:

    docker compose run --rm worker python -m worker.exchange_rates

Source: ČNB, kurzy devizového trhu, the yearly text file rok.txt. A header
'Datum|1 AUD|...|100 JPY|...' gives the amount and code of each column, then
one row per working day '02.01.2025|15,020|...' (CZK for the amount, decimal
comma); when the list of currencies changes, a new header precedes that day.
The ČNB publishes the rates on working days at about 14:30. Terms of use of
the ČNB web: the data may be stored and shared with "Zdroj: ČNB".

The table holds CZK for 1 unit of a currency, like the ČNB rate list
(czk_rate in sql/calc.sql); a rate quoted for 100 or 1000 units is divided
by that amount. Only currencies listed in public.currencies are stored; CZK
is the base and has no rate. A currency the ČNB does not quote gets no rate
(its amounts show up as missing_rate in the reports).

What is downloaded: always the current year, which also tells which
currencies the ČNB quotes. Then, for every currency, the years from its latest
stored ČNB rate; a quoted currency without any stored rate (e.g. just added)
gets its history from EXCHANGE_RATES_FROM. Usually that is one file a day.
Rates entered by hand (source other than ČNB) are never overwritten.

Environment:
    OWNER_DATABASE_URL    connection of the table owner (file .env.owner)
    EXCHANGE_RATES_FROM   first year of the history, default 1999
"""
import os
import sys
import time
from datetime import date, datetime
from decimal import Decimal

import psycopg2
from psycopg2.extras import execute_values

from worker.index_returns import download

YEAR_URL = ("https://www.cnb.cz/cs/financni-trhy/devizovy-trh/kurzy-devizoveho-trhu/"
            "kurzy-devizoveho-trhu/rok.txt?rok={}")
SOURCE = "ČNB"
FROM_YEAR = int(os.getenv("EXCHANGE_RATES_FROM", "1999"))
PAUSE_SECONDS = 1           # between yearly files of the history; the ČNB limits excessive access


def parse_cnb_year(data: bytes) -> dict:
    """{day: {code: CZK per 1 unit}} of a ČNB yearly file."""
    days, columns = {}, None
    for line in data.decode("utf-8", errors="replace").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if cells[0] == "Datum":                              # header: '1 AUD', '100 JPY', ...
            columns = []
            for cell in cells[1:]:
                amount, _, code = cell.partition(" ")
                columns.append((int(amount), code) if code else None)
            continue
        if columns is None or len(cells[0]) != 10:
            continue
        day = datetime.strptime(cells[0], "%d.%m.%Y").date()
        rates = {}
        for column, value in zip(columns, cells[1:]):
            if column and value:
                amount, code = column
                rate = Decimal(value.replace(",", ".")) / amount
                if rate <= 0:
                    raise ValueError(f"{day}: rate of {code} is not positive")
                rates[code] = rate
        days[day] = rates
    return days


def rate_rows(days: dict, codes) -> list:
    """Rows (code, day, CZK per 1 unit) for public.exchange_rates, only of the given currencies."""
    return [(code, day, rates[code])
            for day, rates in sorted(days.items())
            for code in sorted(codes) if code in rates]


def load(conn, today=None) -> list:
    """Download the missing rates and store them; returns the years that failed."""
    today = today or date.today()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT c.code, max(r.rate_date) FROM public.currencies c
                       LEFT JOIN public.exchange_rates r ON r.currency_code = c.code AND r.source = %s
                       WHERE c.code <> 'CZK'
                       GROUP BY c.code""", (SOURCE,))
        latest = dict(cur.fetchall())                        # currency -> latest ČNB rate or None
    if not latest:
        return []
    files = {}

    def year_file(year):
        if year not in files:
            if files:
                time.sleep(PAUSE_SECONDS)
            files[year] = parse_cnb_year(download(YEAR_URL.format(year)))
        return files[year]

    try:
        quoted = {code for rates in year_file(today.year).values() for code in rates}
    except Exception as exc:
        print(f"exchange rates {today.year}: FAILED - {exc}", file=sys.stderr)
        return [today.year]
    starts = {code: day.year if day else FROM_YEAR for code, day in latest.items()
              if day or code in quoted}
    not_quoted = sorted(set(latest) - set(starts))
    if not_quoted and quoted:                                # early in January the year is still empty
        print("exchange rates: the ČNB does not quote " + ", ".join(not_quoted), file=sys.stderr)

    failed = []
    for year in range(min(starts.values(), default=today.year), today.year + 1):
        try:
            rows = rate_rows(year_file(year), [code for code, start in starts.items() if start <= year])
            if not rows:
                if year == today.year and today <= date(year, 1, 7):
                    continue                                 # the first rates of a year may not be out yet
                raise ValueError("the source returned no rates (has its format changed?)")
            with conn, conn.cursor() as cur:
                # Corrected ČNB rates replace the stored ones; rates entered by hand stay.
                execute_values(cur, """
                    INSERT INTO public.exchange_rates (currency_code, rate_date, rate, source) VALUES %s
                    ON CONFLICT (currency_code, rate_date) DO UPDATE SET rate = EXCLUDED.rate
                    WHERE public.exchange_rates.source = EXCLUDED.source
                      AND public.exchange_rates.rate IS DISTINCT FROM EXCLUDED.rate""",
                    [(code, day, rate, SOURCE) for code, day, rate in rows])
            print(f"exchange rates {year}: {len(rows)} rates, {rows[0][1]} to {rows[-1][1]}")
        except Exception as exc:                 # one year must not stop the others
            failed.append(year)
            print(f"exchange rates {year}: FAILED - {exc}", file=sys.stderr)
    return failed


if __name__ == "__main__":
    url = os.getenv("OWNER_DATABASE_URL", "")
    if not url:
        sys.exit("Set OWNER_DATABASE_URL (file .env.owner) to the table owner connection")
    # Same as the worker: only pg_catalog is searched, every table is schema-qualified.
    connection = psycopg2.connect(url, options="-c search_path=pg_catalog")
    try:
        sys.exit(1 if load(connection) else 0)
    finally:
        connection.close()
