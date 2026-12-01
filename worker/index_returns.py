"""Download of the index series the portfolio outlook is simulated with.

Every series listed in public.index_series (or only the given codes) is
downloaded, converted to monthly returns and stored in public.index_returns.
Each series is stored in its own transaction: a source that fails or changes
its format leaves its stored history untouched and the others still load.
Only complete months are stored (the current month is left out).

Where each series comes from, its licence and how its return is calculated
is recorded in sql/projection.sql (table index_series).

Environment:
    OWNER_DATABASE_URL       connection of the table owner (file .env.owner)
    WORLDBANK_MONTHLY_URL    World Bank Pink Sheet workbook; the address changes
                             every year (Commodity Markets page, "Monthly prices")
"""
import bisect
import csv
import functools
import io
import math
import os
import sys
import urllib.request
import zipfile
from datetime import date, timedelta

import psycopg2
from psycopg2.extras import execute_values

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.French/ftp/{}_CSV.zip"
EUROSTAT = ("https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/"
            "irt_lt_mcby_m/M.MCBY.{}?format=SDMX-CSV")
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"
CNB_REPO = "https://www.cnb.cz/cs/casto-kladene-dotazy/.galleries/vyvoj_repo_historie.txt"
WORLDBANK = os.getenv("WORLDBANK_MONTHLY_URL") or (
    "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/"
    "related/CMO-Historical-Data-Monthly.xlsx")


MAX_BYTES = 50_000_000                      # no source is near this; guards against a runaway download


def download(url: str) -> bytes:
    # FRED requires an explicit Accept header.
    request = urllib.request.Request(url, headers={"User-Agent": "fincare-worker/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{url} is larger than {MAX_BYTES} bytes")
    return data


# Within one run each file is downloaded once (the Pink Sheet serves gold and
# silver). Code that runs for days in the worker uses download() instead.
fetch = functools.lru_cache(maxsize=None)(download)


def month_of(year: int, month: int) -> date:
    return date(year, month, 1)


def previous_month(month: date) -> date:
    return (month - timedelta(days=1)).replace(day=1)


# ---------------------------------------------------------
# Parsers: downloaded file -> {first day of month: value}
# ---------------------------------------------------------
def parse_french(data: bytes) -> dict:
    """Market return (Mkt-RF + RF, in percent) of a Fama/French factors CSV in a zip.
    The monthly table comes first (rows YYYYMM); the annual table after it is ignored."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        member = next(info for info in archive.infolist() if info.filename.lower().endswith(".csv"))
        if member.file_size > MAX_BYTES:
            raise ValueError("the CSV in the zip is too large")
        text = archive.read(member).decode("latin-1")
    values, header = {}, None
    for row in csv.reader(io.StringIO(text)):
        cells = [cell.strip() for cell in row]
        if header is None:
            if "Mkt-RF" in cells:
                header = cells
            continue
        if not cells or len(cells[0]) != 6 or not cells[0].isdigit():
            break                                             # end of the monthly table
        market, riskfree = float(cells[header.index("Mkt-RF")]), float(cells[header.index("RF")])
        if market > -99 and riskfree > -99:                   # -99.99 = missing
            values[month_of(int(cells[0][:4]), int(cells[0][4:]))] = (market + riskfree) / 100
    return values


def parse_eurostat(data: bytes) -> dict:
    """Monthly yields (OBS_VALUE in percent, TIME_PERIOD 2024-01) of a Eurostat SDMX-CSV file."""
    values = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        if row.get("OBS_VALUE"):
            year, month = row["TIME_PERIOD"].replace("M", "-").split("-")
            values[month_of(int(year), int(month))] = float(row["OBS_VALUE"]) / 100
    return values


def parse_fred_month_end(data: bytes) -> dict:
    """Last observation of every month of a FRED CSV (date, value in percent; '.' or empty = missing)."""
    values = {}
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
    next(rows)                                                # header
    for day, value in rows:
        if value not in ("", "."):
            observed = date.fromisoformat(day)
            values[month_of(observed.year, observed.month)] = float(value) / 100   # rows are in date order
    return values


def parse_cnb_repo(data: bytes, today: date) -> dict:
    """Average 2T repo rate of every complete month from the ČNB history of rate changes
    (lines YYYYMMDD|11,30: valid from that day, percent with a decimal comma)."""
    changes = []
    for line in data.decode("utf-8-sig").splitlines()[1:]:
        if "|" in line:
            day, rate = line.strip().split("|")
            changes.append((date(int(day[:4]), int(day[4:6]), int(day[6:8])), float(rate.replace(",", ".")) / 100))
    changes.sort()
    starts = [day for day, _ in changes]
    values, month = {}, month_of(starts[0].year, starts[0].month)
    month = (month + timedelta(days=32)).replace(day=1)      # first month known from its first day
    while month < month_of(today.year, today.month):
        following = (month + timedelta(days=32)).replace(day=1)
        days = [month + timedelta(days=n) for n in range((following - month).days)]
        values[month] = sum(changes[bisect.bisect_right(starts, day) - 1][1] for day in days) / len(days)
        month = following
    return values


def parse_worldbank(data: bytes, commodity: str) -> dict:
    """Monthly average prices of one commodity from the Pink Sheet workbook
    (sheet 'Monthly Prices', a header cell with the commodity name, rows 1960M01).
    openpyxl parses the workbook's XML through defusedxml when it is installed
    (worker/requirements.txt), which guards against malicious XML."""
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True)["Monthly Prices"]
    values, column = {}, None
    for row in sheet.iter_rows(values_only=True):
        if column is None:
            names = [str(cell or "").strip().lower() for cell in row]
            if commodity.lower() in names:
                column = names.index(commodity.lower())
            continue
        label = str(row[0] or "")
        if (len(label) == 7 and label[4] == "M" and column < len(row)
                and isinstance(row[column], (int, float))):
            values[month_of(int(label[:4]), int(label[5:]))] = float(row[column])
    return values


# ---------------------------------------------------------
# Conversions to monthly returns
# ---------------------------------------------------------
def price_returns(prices: dict) -> dict:
    """Return of a month = price / price of the month before - 1."""
    return {month: price / prices[previous_month(month)] - 1
            for month, price in prices.items() if previous_month(month) in prices}


def rate_returns(rates: dict) -> dict:
    """Money market: a month earns the average yearly rate of that month, (1 + r)^(1/12) - 1."""
    return {month: (1 + rate) ** (1 / 12) - 1 for month, rate in rates.items()}


def bond_returns(yields: dict, maturity: int = 10) -> dict:
    """Monthly return of a par bond with constant maturity from its yields (Swinkels 2019):

        R_t = (1 + Y_{t-1})^(1/12) - 1 - D_t * (Y_t - Y_{t-1}) + 1/2 * C_t * (Y_t - Y_{t-1})^2

    D_t and C_t are the modified duration and convexity of a par bond with
    semi-annual coupons at the yield Y_t (Swinkels 2019, equations 1 and 2)."""
    returns = {}
    for month, current in yields.items():
        before = yields.get(previous_month(month))
        if before is None:
            continue
        y = current if abs(current) >= 1e-4 else math.copysign(1e-4, current)   # the formulas divide by y
        discount = (1 + y / 2) ** (2 * maturity)
        duration = (1 - 1 / discount) / y
        convexity = 2 / y ** 2 * (1 - 1 / discount) - 2 * maturity / (y * (1 + y / 2) ** (2 * maturity + 1))
        change = current - before
        returns[month] = (1 + before) ** (1 / 12) - 1 - duration * change + convexity * change ** 2 / 2
    return returns


# Code in public.index_series -> how to get its monthly returns.
SERIES = {
    "french_north_america": lambda today: parse_french(fetch(FRENCH.format("North_America_3_Factors"))),
    "french_europe": lambda today: parse_french(fetch(FRENCH.format("Europe_3_Factors"))),
    "french_japan": lambda today: parse_french(fetch(FRENCH.format("Japan_3_Factors"))),
    "french_asia_pacific_ex_japan": lambda today: parse_french(fetch(FRENCH.format("Asia_Pacific_ex_Japan_3_Factors"))),
    "french_emerging": lambda today: parse_french(fetch(FRENCH.format("Emerging_5_Factors"))),
    "eurostat_cz_10y": lambda today: bond_returns(parse_eurostat(fetch(EUROSTAT.format("CZ")))),
    "eurostat_ea_10y": lambda today: bond_returns(parse_eurostat(fetch(EUROSTAT.format("EA")))),
    "fred_dgs10": lambda today: bond_returns(parse_fred_month_end(fetch(FRED.format("DGS10")))),
    "cnb_repo": lambda today: rate_returns(parse_cnb_repo(fetch(CNB_REPO), today)),
    "worldbank_gold": lambda today: price_returns(parse_worldbank(fetch(WORLDBANK), "Gold")),
    "worldbank_silver": lambda today: price_returns(parse_worldbank(fetch(WORLDBANK), "Silver")),
}


def load(conn, codes=None, today=None) -> list:
    """Download and store the series; returns the codes that failed."""
    today = today or date.today()
    with conn, conn.cursor() as cur:
        cur.execute("SELECT code FROM public.index_series ORDER BY code")
        known = [code for (code,) in cur.fetchall()]
    failed = []
    for code in known:
        if codes and code not in codes:
            continue
        try:
            if code not in SERIES:
                raise ValueError("no download is defined for this series")
            returns = {month: value for month, value in SERIES[code](today).items()
                       if month < month_of(today.year, today.month)}       # complete months only
            if not returns:
                raise ValueError("the source returned no data (has its format changed?)")
            with conn, conn.cursor() as cur:
                # Revised values replace the stored ones; unchanged rows keep their loaded_at.
                execute_values(cur, """
                    INSERT INTO public.index_returns (series, month, return) VALUES %s
                    ON CONFLICT (series, month) DO UPDATE SET return = EXCLUDED.return, loaded_at = now()
                    WHERE public.index_returns.return IS DISTINCT FROM EXCLUDED.return""",
                    [(code, month, round(value, 10)) for month, value in sorted(returns.items())])
            print(f"{code}: {len(returns)} months, {min(returns):%Y-%m} to {max(returns):%Y-%m}")
        except Exception as exc:                 # one source must not stop the others
            failed.append(code)
            print(f"{code}: FAILED - {exc}", file=sys.stderr)
    return failed


if __name__ == "__main__":
    url = os.getenv("OWNER_DATABASE_URL", "")
    if not url:
        sys.exit("Set OWNER_DATABASE_URL (file .env.owner) to the table owner connection")
    # Same as the worker: only pg_catalog is searched, every table is schema-qualified.
    connection = psycopg2.connect(url, options="-c search_path=pg_catalog")
    try:
        sys.exit(1 if load(connection, sys.argv[1:]) else 0)
    finally:
        connection.close()
