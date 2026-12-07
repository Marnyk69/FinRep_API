"""Calculation worker: simulates the outlook of a client's portfolio.

It runs in its own container on the internal network. The API tells it only
which client to recalculate; the worker reads the inputs from the database
and writes the outputs itself. It is the only component of the web stack
with the table owner's connection, so it is never published outside.

Only the part of the portfolio whose subclass has an index series with
enough history is simulated; the rest is listed as excluded, together with
the covered share.

Besides that the worker keeps the exchange rates current by itself: it loads
the ČNB rates when it starts and then every day after they are published
(worker/exchange_rates.py).

Environment:
    OWNER_DATABASE_URL          connection of the table owner (file .env.owner)
    WORKER_TOKEN                shared secret the API sends as a Bearer token
    PROJECTION_HORIZON_MONTHS   120
    PROJECTION_SIMULATIONS      5000
    PROJECTION_SEED             20260101 (same seed = same result)
    EXCHANGE_RATES_DAILY        true (false = rates are loaded some other way)
    EXCHANGE_RATES_HOUR_UTC     14 (the ČNB publishes at about 14:30 Prague time)
"""
import asyncio
import hmac
import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

import numpy as np
import psycopg2
from fastapi import FastAPI, Header, HTTPException

from worker import exchange_rates
from worker.simulation import Scenario, draw_months, simulate

HORIZON = int(os.getenv("PROJECTION_HORIZON_MONTHS", "120"))
SIMULATIONS = int(os.getenv("PROJECTION_SIMULATIONS", "5000"))
SEED = int(os.getenv("PROJECTION_SEED", "20260101"))
# History a series needs, as PRIIPs asks of a benchmark or proxy (Delegated
# Regulation 2017/653, Annex IV point 5): longer than 10 years and 5 years
# longer than the holding period, here the horizon of the outlook.
MIN_HISTORY = max(10 * 12 + 1, HORIZON + 5 * 12)
CURRENCY = "CZK"                       # holding_allocation() works with CZK values
RATES_RETRY_SECONDS = 3600             # after a failed download


@asynccontextmanager
async def lifespan(app):
    # Fail at start, not at the first request, when the configuration is wrong.
    url, _ = settings()
    conn = connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT session_user = 'app_backend'")
            if cur.fetchone()[0]:
                raise RuntimeError("OWNER_DATABASE_URL must not be the app_backend connection")
    finally:
        conn.close()
    rates = None
    if os.getenv("EXCHANGE_RATES_DAILY", "true").lower() != "false":
        rates = asyncio.create_task(keep_rates_current(url, int(os.getenv("EXCHANGE_RATES_HOUR_UTC", "14"))))
    yield
    if rates:
        rates.cancel()


def seconds_until(hour: int, now: datetime) -> float:
    """Seconds from now to the next hour:00 UTC."""
    run = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if run <= now:
        run += timedelta(days=1)
    return (run - now).total_seconds()


def load_rates(url) -> list:
    conn = connect(url)
    try:
        return exchange_rates.load(conn)
    finally:
        conn.close()


async def keep_rates_current(url, hour, sleep=asyncio.sleep):
    """Exchange rates: at start, then every day at hour:00 UTC; after a failure again in an hour.
    A missed day is caught up by the next run (the yearly file holds every day)."""
    while True:
        try:
            failed = await asyncio.to_thread(load_rates, url)
        except Exception as exc:                 # e.g. the database is restarting
            print(f"exchange rates: FAILED - {exc}", file=sys.stderr)
            failed = True
        await sleep(RATES_RETRY_SECONDS if failed else seconds_until(hour, datetime.now(timezone.utc)))


app = FastAPI(title="Fincare worker", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def settings():
    url, token = os.getenv("OWNER_DATABASE_URL", ""), os.getenv("WORKER_TOKEN", "")
    if not url:
        raise RuntimeError("Set OWNER_DATABASE_URL (file .env.owner) to the table owner connection")
    if len(token) < 16:
        raise RuntimeError("Set WORKER_TOKEN to a random secret of at least 16 characters")
    return url, token


def connect(url):
    # Only pg_catalog is searched and every table is schema-qualified: nothing
    # created in schema public by another role can be picked up by mistake.
    return psycopg2.connect(url, options="-c search_path=pg_catalog")


def authorize(authorization):
    _, token = settings()
    scheme, _, given = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
        raise HTTPException(401, "Invalid credentials")


def add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    last = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date(year, month, min(day.day, last))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/projections/clients/{client_id}")
def recalculate(client_id: int, authorization: str | None = Header(default=None)):
    authorize(authorization)
    url, _ = settings()
    conn = connect(url)
    try:
        with conn:                                   # one transaction, rolled back on any error
            with conn.cursor() as cur:
                return project_client(cur, client_id)
    finally:
        conn.close()


def project_client(cur, client_id):
    # The row lock keeps an archive / delete of the client from interleaving.
    cur.execute("""SELECT advisor_id, is_active, first_name || ' ' || last_name
                   FROM public.clients WHERE id = %s FOR UPDATE""", (client_id,))
    client = cur.fetchone()
    if client is None:
        raise HTTPException(404, "Client not found")
    advisor_id, is_active, client_name = client      # the name goes to the outputs for BI
    if not is_active:
        raise HTTPException(422, "The client is archived")

    # Holdings split into subclasses by the same rules as the reports
    # (calc.sql, holding_allocation); 'unclassified' = no or incomplete weights.
    # Sold products (value 0) only matter for past returns, not for the outlook.
    cur.execute("""SELECT a.product_id, p.title, p.ter, a.as_of_date,
                          a.item_name, a.value_czk, s.index_series
                   FROM public.holding_allocation(ARRAY[%s]::bigint[]) a
                   JOIN public.products p ON p.id = a.product_id
                   LEFT JOIN public.product_subclasses s ON s.code = a.item_code
                   WHERE a.dimension = 'subclass' AND a.value_czk <> 0""", (client_id,))
    parts = [dict(zip(("product_id", "title", "ter", "as_of_date", "subclass_name", "value", "series"), row))
             for row in cur.fetchall()]
    portfolio_value = float(sum(part["value"] for part in parts))
    if not parts or portfolio_value <= 0:
        raise HTTPException(422, "The client has no calculated portfolio; recalculate the reports first")
    as_of_date = max(part["as_of_date"] for part in parts)

    # Split proposed by the advisor: weights of subclasses, adding up to 1.
    cur.execute("""SELECT s.name, s.index_series, t.weight FROM public.client_sim_allocations t
                   JOIN public.product_subclasses s ON s.id = t.product_subclass_id
                   WHERE t.client_id = %s""", (client_id,))
    proposal = cur.fetchall()

    # Index returns of every series in play; a series is used only with enough history.
    wanted = sorted({part["series"] for part in parts if part["series"]} | {series for _, series, _ in proposal if series})
    cur.execute("SELECT series, month, return FROM public.index_returns WHERE series = ANY (%s)", (wanted,))
    history = {}
    for series, month, value in cur.fetchall():
        history.setdefault(series, {})[month] = float(value)
    usable = {series for series, months in history.items() if len(months) >= MIN_HISTORY}

    short = sorted(name for name, series, _ in proposal if series not in usable)
    if short:
        raise HTTPException(422, f"The proposed split uses a subclass without {MIN_HISTORY} months of "
                                 "index returns: " + ", ".join(short))

    # Covered part: subclasses with a usable series. Everything else is excluded.
    covered, excluded, fees, missing_ter = {}, [], 0.0, {}
    for part in parts:
        value = float(part["value"])
        if part["series"] in usable:
            covered[part["series"]] = covered.get(part["series"], 0.0) + value
            if part["ter"] is None:
                missing_ter[part["product_id"]] = part["title"]
            else:
                fees += value * float(part["ter"])
        else:                          # no series (also "Nezařazeno") or too short a series
            excluded.append({"product_id": part["product_id"], "title": part["title"],
                             "subclass": part["subclass_name"], "value": round(value, 2),
                             "reason": "no_series" if part["series"] is None else "short_history"})
    start_value = sum(covered.values())
    if start_value <= 0:
        raise HTTPException(422, f"No part of the portfolio is in a subclass whose index series has "
                                 f"{MIN_HISTORY} months of returns")
    excluded.sort(key=lambda item: (-item["value"], item["title"], item["subclass"]))

    # Only months that every series in play has, so that one draw is one real
    # month for all of them.
    columns = sorted(set(covered) | {series for _, series, _ in proposal})
    months = sorted(set.intersection(*(set(history[series]) for series in columns)))
    if len(months) < MIN_HISTORY:
        raise HTTPException(422, f"At least {MIN_HISTORY} months of index returns common to all "
                                 f"series in play are needed, {len(months)} found")
    returns = np.array([[history[series][month] for series in columns] for month in months])

    # Yearly cost of the covered holdings, weighted by value. The proposal does
    # not name products, so the same cost is used for it.
    missing = [{"product_id": product_id, "title": title}
               for product_id, title in sorted(missing_ter.items(), key=lambda item: (item[1], item[0]))]
    fee = None if missing else fees / start_value
    scenarios = {}
    if fee is not None:
        scenarios["current"] = Scenario(np.array([covered.get(series, 0.0) / start_value for series in columns]), fee)
        if proposal:
            target = {}
            for _, series, weight in proposal:
                target[series] = target.get(series, 0.0) + float(weight)
            scenarios["target"] = Scenario(np.array([target.get(series, 0.0) for series in columns]), fee)

    cur.execute("DELETE FROM public.rpt_client_projection WHERE client_id = %s", (client_id,))
    cur.execute("DELETE FROM public.rpt_client_projection_info WHERE client_id = %s", (client_id,))
    points = []
    if scenarios:
        draws = draw_months(len(months), SIMULATIONS, HORIZON, SEED)   # shared by both scenarios
    for name, scenario in scenarios.items():
        bands = simulate(start_value, returns, scenario, draws)
        points += [(advisor_id, client_id, client_name, name, index, add_months(as_of_date, index),
                    round(float(low), 2), round(float(median), 2), round(float(high), 2))
                   for index, (low, median, high) in enumerate(bands)]
    cur.executemany("""INSERT INTO public.rpt_client_projection
        (advisor_id, client_id, client_name, scenario, month_index, value_date, p10, p50, p90)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""", points)
    cur.execute("""INSERT INTO public.rpt_client_projection_info
        (advisor_id, client_id, client_name, currency_code, as_of_date, portfolio_value, start_value,
         covered_share, excluded, horizon_months, simulations, seed, returns_from, returns_to,
         fee_current, fee_target, has_target, missing_ter, calculated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp())""",
                (advisor_id, client_id, client_name, CURRENCY, as_of_date, round(portfolio_value, 2),
                 round(start_value, 2),
                 round(start_value / portfolio_value, 6), json.dumps(excluded, ensure_ascii=False),
                 HORIZON, SIMULATIONS, SEED, months[0], months[-1], fee,
                 fee if proposal and fee is not None else None, bool(proposal),
                 json.dumps(missing, ensure_ascii=False)))
    return {"status": "missing_ter" if missing else "ok", "scenarios": list(scenarios),
            "history_months": len(months), "covered_share": round(start_value / portfolio_value, 6)}
