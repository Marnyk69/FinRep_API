"""The calculation worker: the simulation itself and the whole path
API -> worker over HTTP -> database -> API."""
import os
import socket
import threading
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import psycopg2
import pytest
import uvicorn

from worker import main as worker_main
from worker.simulation import Scenario, draw_months, simulate

TOKEN = "worker-test-token-0123456789"
ROOT = Path(__file__).resolve().parents[1]


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


# ------------------------------------------------------------ the simulation
def test_simulation_is_exact_for_constant_returns():
    returns = np.array([[0.01, 0.002]] * 36)
    draws = draw_months(36, 200, 24, seed=1)
    bands = simulate(1000, returns, Scenario(np.array([0.5, 0.5]), 0.0), draws)
    assert bands.shape == (25, 3) and list(bands[0]) == [1000, 1000, 1000]
    assert np.allclose(bands[:, 0], bands[:, 2])                         # no randomness left
    assert np.allclose(bands[24], 1000 * 1.006 ** 24)
    # the yearly fee is deducted every month
    bands = simulate(1000, returns, Scenario(np.array([1.0, 0.0]), 0.012), draws)
    assert np.allclose(bands[12], 1000 * (1 + 0.01 - 0.012 / 12) ** 12)


def test_simulation_is_repeatable_and_scenarios_share_the_draws():
    rng = np.random.default_rng(7)
    returns = rng.normal([0.006, 0.002], [0.045, 0.012], size=(240, 2))
    draws = draw_months(240, 4000, 120, seed=42)
    assert (draws == draw_months(240, 4000, 120, seed=42)).all()
    assert (draws != draw_months(240, 4000, 120, seed=43)).any()
    risky = simulate(1000, returns, Scenario(np.array([0.9, 0.1]), 0.0), draws)
    same = simulate(1000, returns, Scenario(np.array([0.9, 0.1]), 0.0), draws)
    calm = simulate(1000, returns, Scenario(np.array([0.1, 0.9]), 0.0), draws)
    assert (risky == same).all()                                          # identical scenario, identical band
    assert (risky[1:, 0] < risky[1:, 1]).all() and (risky[1:, 1] < risky[1:, 2]).all()
    # more shares: a wider band at the end
    assert risky[120, 2] - risky[120, 0] > calm[120, 2] - calm[120, 0]
    assert risky[120, 2] > calm[120, 2] and risky[120, 0] < calm[120, 0]


def test_required_history_follows_priips():
    # more than 10 years and 5 years more than the horizon (PRIIPs Annex IV point 5)
    assert worker_main.HORIZON == 120 and worker_main.MIN_HISTORY == 180


def test_month_arithmetic():
    assert worker_main.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert worker_main.add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert worker_main.add_months(date(2026, 11, 12), 120) == date(2036, 11, 12)
    assert worker_main.add_months(date(2026, 11, 12), 2) == date(2027, 1, 12)


# ------------------------------------------------- API -> worker -> database
@pytest.fixture
def running_worker(monkeypatch):
    """The real worker application served over HTTP, as in its container."""
    import os
    monkeypatch.setattr(worker_main, "settings", lambda: (os.environ["TEST_DATABASE_URL"], TOKEN))
    monkeypatch.setenv("EXCHANGE_RATES_DAILY", "false")      # no download from the tests (test_exchange_rates)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(worker_main.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    monkeypatch.setenv("WORKER_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("WORKER_TOKEN", TOKEN)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def portfolio(api, headers, auth_user, admin):
    """A separate advisor: one client, 1000 CZK in a fund that is 60 % European
    shares, 20 % USD government bonds and 20 % direct real estate funds
    (a subclass without a series), yearly cost 1.2 %."""
    actor = headers(auth_user["id"])

    def post(path, payload):
        return checked(api.post(path, headers=actor, json=payload))

    client = post("/clients", {"first_name": "Work", "last_name": "Er"})["id"]
    account = post(f"/clients/{client}/accounts", {"account_number": "worker-1", "currency_code": "CZK"})["id"]
    product = post("/products", {"title": "Fund", "product_class_id": 1, "currency_code": "CZK", "ter": "0.012"})["id"]
    for code, weight in (("equity_europe", "0.6"), ("bonds_gov_usd", "0.2"), ("real_estate_direct", "0.2")):
        checked(api.put(f"/products/{product}/subclass-weights/{subclass(admin, code)}/2026-01-01",
                        headers=actor, json={"weight": weight}))
    holding = post(f"/accounts/{account}/account-products", {"product_id": product, "currency_code": "CZK"})["id"]
    post(f"/account-products/{holding}/flows", [
        {"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-01-05", "value": "900"}])
    post(f"/account-products/{holding}/valuations", [
        {"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "1000"}])
    checked(api.post("/reports/refresh", headers=actor))
    yield {"auth": actor, "client": client, "product": product, "user": auth_user,
           "path": f"/clients/{client}/reports/projection"}
    with admin.cursor() as cur:
        cur.execute("SELECT public.delete_client(id) FROM public.clients WHERE advisor_id=%s", (auth_user["id"],))
        cur.execute("DELETE FROM products WHERE advisor_id=%s", (auth_user["id"],))
        cur.execute("DELETE FROM index_returns")
        cur.execute("DELETE FROM client_report_deletions WHERE advisor_id=%s", (auth_user["id"],))


def subclass(admin, code):
    with admin.cursor() as cur:
        cur.execute("SELECT id FROM product_subclasses WHERE code = %s", (code,))
        return cur.fetchone()[0]


def set_returns(admin, series, values, start=date(2008, 1, 1)):
    with admin.cursor() as cur:
        cur.execute("DELETE FROM index_returns WHERE series=%s", (series,))
        cur.executemany("INSERT INTO index_returns(series, month, return) VALUES (%s, %s, %s)",
                        [(series, worker_main.add_months(start, index), value) for index, value in enumerate(values)])


def test_outlook_end_to_end(api, headers, admin, direct, running_worker, portfolio):
    actor, path, client = portfolio["auth"], portfolio["path"], portfolio["client"]
    sim = f"/clients/{client}/sim-allocation"

    # Reasons why nothing can be calculated come back with an explanation.
    refused = checked(api.get(path, headers=actor))
    assert refused["info"] is None
    assert refused["detail"] == "No part of the portfolio is in a subclass whose index series has 180 months of returns"
    set_returns(admin, "french_europe", [0.01] * 179)                    # one month short
    assert checked(api.get(path, headers=actor))["detail"] == refused["detail"]

    # Constant index returns make the result exactly computable. The USD bond
    # series is too short and the real estate subclass has no series: only
    # the European shares (60 %) are simulated.
    set_returns(admin, "french_europe", [0.01] * 200)                    # 2008-01 .. 2024-08
    set_returns(admin, "fred_dgs10", [0.003] * 60)
    result = checked(api.get(path, headers=actor))                       # the first read calculates
    assert result["detail"] is None
    info = result["info"]
    assert (Decimal(info["portfolio_value"]), Decimal(info["start_value"]), Decimal(info["covered_share"])) == (
        1000, 600, Decimal("0.6"))
    assert [{**item, "value": Decimal(item["value"])} for item in info["excluded"]] == [
        {"product_id": portfolio["product"], "title": "Fund", "subclass": "Dluhopisy – Státní USD",
         "value": 200, "reason": "short_history"},
        {"product_id": portfolio["product"], "title": "Fund", "subclass": "Nemovitosti – Přímé nemovitostní fondy",
         "value": 200, "reason": "no_series"}]
    assert (info["horizon_months"], info["simulations"], info["seed"]) == (
        worker_main.HORIZON, worker_main.SIMULATIONS, worker_main.SEED)
    assert (info["returns_from"], info["returns_to"], info["has_target"], info["fee_target"]) == (
        "2008-01-01", "2024-08-01", False, None)
    assert (Decimal(info["fee_current"]), info["currency_code"]) == (Decimal("0.012"), "CZK")
    with admin.cursor() as cur:                                          # the name for BI in both outputs
        cur.execute("""SELECT DISTINCT client_name FROM public.rpt_client_projection WHERE client_id = %s
                       UNION SELECT client_name FROM public.rpt_client_projection_info WHERE client_id = %s""",
                    (client, client))
        assert cur.fetchall() == [("Work Er",)] and info["client_name"] == "Work Er"
    assert result["stale"] is False and result["target"] == [] and len(result["current"]) == worker_main.HORIZON + 1
    first, last = result["current"][0], result["current"][-1]
    assert (first["month_index"], Decimal(first["p50"]), first["value_date"]) == (0, 600, info["as_of_date"])
    expected = Decimal(str(round(600 * (1 + 0.01 - 0.012 / 12) ** worker_main.HORIZON, 2)))
    assert Decimal(last["p10"]) == Decimal(last["p50"]) == Decimal(last["p90"]) == expected
    assert last["value_date"] == worker_main.add_months(date.fromisoformat(info["as_of_date"]),
                                                         worker_main.HORIZON).isoformat()

    # The worker splits the holdings by the same rules as the allocation report.
    report = checked(api.get(f"/clients/{client}/reports/allocation?dimension=subclass", headers=actor))
    assert {r["item_code"]: Decimal(r["value_czk"]) for r in report} == {
        "equity_europe": 600, "bonds_gov_usd": 200, "real_estate_direct": 200}
    classes = checked(api.get(f"/clients/{client}/reports/allocation?dimension=class", headers=actor))
    assert {r["item_code"]: Decimal(r["value_czk"]) for r in classes} == {
        "equity": 600, "bonds": 200, "real_estate": 200}

    # The proposed split needs a series with enough history for each of its subclasses.
    shares, bonds = subclass(admin, "equity_europe"), subclass(admin, "bonds_gov_czk")
    target = [{"product_subclass_id": shares, "weight": "0.5"}, {"product_subclass_id": bonds, "weight": "0.5"}]
    checked(api.put(sim, headers=actor, json=target))                  # saved; the worker cannot calculate yet
    waiting = checked(api.get(path, headers=actor))
    assert waiting["stale"] is True
    assert waiting["detail"] == "The proposed split uses a subclass without 180 months of index returns: Státní CZK"
    assert waiting["current"] == result["current"]                     # the older result is still served
    # Only months common to every series in play are used (the bond series starts a year later).
    set_returns(admin, "eurostat_cz_10y", [0.002] * 190, start=date(2009, 1, 1))
    both = checked(api.get(path, headers=actor))
    assert both["stale"] is False
    assert (both["info"]["returns_from"], both["info"]["returns_to"], both["info"]["has_target"]) == (
        "2009-01-01", "2024-08-01", True)
    assert Decimal(both["info"]["fee_target"]) == Decimal("0.012")
    expected_target = Decimal(str(round(600 * (1 + 0.5 * 0.01 + 0.5 * 0.002 - 0.012 / 12) ** worker_main.HORIZON, 2)))
    assert Decimal(both["target"][-1]["p50"]) == expected_target
    assert Decimal(both["current"][-1]["p50"]) == expected                  # unchanged by the proposal

    # Real-looking returns: a band, the same on every run, wider for more shares.
    rng = np.random.default_rng(3)
    set_returns(admin, "french_europe", [round(float(x), 6) for x in rng.normal(0.006, 0.045, 240)])
    set_returns(admin, "eurostat_cz_10y", [round(float(x), 6) for x in rng.normal(0.002, 0.012, 240)])
    split = [{"product_subclass_id": shares, "weight": "0.2"}, {"product_subclass_id": bonds, "weight": "0.8"}]
    checked(api.put(sim, headers=actor, json=split))                   # recalculates by itself
    one = checked(api.get(path, headers=actor))
    checked(api.put(sim, headers=actor, json=split))
    two = checked(api.get(path, headers=actor))
    assert one["stale"] is False and two["info"]["calculated_at"] > one["info"]["calculated_at"]
    strip = lambda r: (r["current"], r["target"])
    assert strip(one) == strip(two)
    end_current, end_target = one["current"][-1], one["target"][-1]
    assert Decimal(end_current["p10"]) < Decimal(end_current["p50"]) < Decimal(end_current["p90"])
    width = lambda p: Decimal(p["p90"]) - Decimal(p["p10"])
    assert width(end_current) > width(end_target)                           # 100 % shares against 20 %

    # New index returns make the stored outlook out of date; the next read recalculates.
    with admin.cursor() as cur:
        cur.execute("UPDATE index_returns SET return = return + 0.0001, loaded_at = clock_timestamp() "
                    "WHERE series = 'french_europe' AND month = '2008-01-01'")
    three = checked(api.get(path, headers=actor))
    assert three["stale"] is False and three["info"]["calculated_at"] > two["info"]["calculated_at"]

    # Nobody else can start or read the calculation; archived clients are refused.
    for stranger in (1, 3):
        checked(api.put(sim, headers=headers(stranger), json=split), 404)
        checked(api.get(path, headers=headers(stranger)), 404)
    with direct("bi_one").cursor() as cur:
        cur.execute("SELECT count(*) FROM public.rpt_client_projection WHERE client_id=%s", (client,))
        assert cur.fetchone()[0] == 0
    checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": False}))
    assert checked(api.get(path, headers=actor))["info"] is None
    checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": True}))
    assert len(checked(api.get(path, headers=actor))["current"]) == worker_main.HORIZON + 1


def test_outlook_after_costs_needs_the_ter_of_every_simulated_product(api, admin, running_worker, portfolio):
    actor, path, client, fund = portfolio["auth"], portfolio["path"], portfolio["client"], portfolio["product"]

    def post(url, payload):
        return checked(api.post(url, headers=actor, json=payload))

    set_returns(admin, "french_europe", [0.01] * 200)
    checked(api.put(f"/clients/{client}/sim-allocation", headers=actor,
                    json=[{"product_subclass_id": subclass(admin, "equity_europe"), "weight": "1"}]))
    land = post("/products", {"title": "Land", "product_class_id": 1, "currency_code": "CZK"})["id"]
    checked(api.put(f"/products/{land}/subclass-weights/{subclass(admin, 'real_estate_direct')}/2026-01-01",
                    headers=actor, json={"weight": "1"}))
    account = checked(api.get(f"/clients/{client}/accounts", headers=actor))[0]["id"]
    holding = post(f"/accounts/{account}/account-products", {"product_id": land, "currency_code": "CZK"})["id"]
    post(f"/account-products/{holding}/flows", [
        {"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-02-02", "value": "500"}])
    post(f"/account-products/{holding}/valuations", [
        {"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "500"}])
    checked(api.post("/reports/refresh", headers=actor))
    known = checked(api.get(path, headers=actor))
    assert known["detail"] is None and known["info"]["missing_ter"] == []
    assert "Land" in {item["title"] for item in known["info"]["excluded"]}
    assert len(known["current"]) == len(known["target"]) == worker_main.HORIZON + 1

    checked(api.patch(f"/products/{fund}", headers=actor, json={"ter": None}))
    unknown = checked(api.get(path, headers=actor))
    assert unknown["stale"] is False and unknown["current"] == [] and unknown["target"] == []
    assert unknown["info"]["missing_ter"] == [{"product_id": fund, "title": "Fund"}]
    assert (unknown["info"]["fee_current"], unknown["info"]["fee_target"], unknown["info"]["has_target"]) == (
        None, None, True)
    assert unknown["detail"] == ("The outlook after costs is not available: the TER of 1 simulated product(s) "
                                 "is missing (see info.missing_ter)")
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.rpt_client_projection WHERE client_id = %s", (client,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT missing_ter, fee_current FROM public.rpt_client_projection_info WHERE client_id = %s",
                    (client,))
        assert cur.fetchone() == ([{"product_id": fund, "title": "Fund"}], None)

    checked(api.patch(f"/products/{fund}", headers=actor, json={"ter": "0"}))
    free = checked(api.get(path, headers=actor))
    assert free["detail"] is None and free["info"]["missing_ter"] == []
    assert Decimal(free["info"]["fee_current"]) == Decimal(free["info"]["fee_target"]) == 0
    assert Decimal(free["current"][-1]["p50"]) == Decimal(str(round(600 * 1.01 ** worker_main.HORIZON, 2)))

    with admin.cursor() as cur:
        cur.execute("ALTER TABLE public.rpt_client_projection_info DROP COLUMN missing_ter")
        cur.execute((ROOT / "sql/projection.sql").read_text(encoding="utf-8-sig"))
        cur.execute("SELECT count(*) FROM public.rpt_client_projection WHERE client_id = %s", (client,))
        assert cur.fetchone()[0] == 0
    again = checked(api.get(path, headers=actor))
    assert again["info"]["missing_ter"] == [] and len(again["current"]) == worker_main.HORIZON + 1


def test_worker_accepts_only_the_shared_secret(running_worker, portfolio):
    import httpx
    url = f"{running_worker}/projections/clients/{portfolio['client']}"
    assert httpx.get(running_worker + "/health").json() == {"status": "ok"}
    for bad in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic " + TOKEN},
                {"Authorization": TOKEN}):
        assert httpx.post(url, headers=bad).status_code == 401
    good = {"Authorization": "Bearer " + TOKEN}
    assert httpx.post(f"{running_worker}/projections/clients/999999999", headers=good).status_code == 404
    assert httpx.post(f"{running_worker}/projections/clients/abc", headers=good).status_code == 422
    assert httpx.post(url, headers=good).status_code == 422                 # no index returns yet
    with psycopg2.connect(os.environ["TEST_DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("UPDATE clients SET is_active = false WHERE id = %s", (portfolio["client"],))
    archived = httpx.post(url, headers=good)
    assert archived.status_code == 422 and archived.json()["detail"] == "The client is archived"
    for path in ("/docs", "/openapi.json"):
        assert httpx.get(running_worker + path).status_code == 404


def test_worker_refuses_to_start_without_configuration(monkeypatch):
    for url, token in (("", TOKEN), ("postgresql://x", "short")):
        monkeypatch.setenv("OWNER_DATABASE_URL", url)
        monkeypatch.setenv("WORKER_TOKEN", token)
        with pytest.raises(RuntimeError):
            worker_main.settings()
