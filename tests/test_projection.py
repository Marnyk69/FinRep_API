"""API part of the portfolio outlook: the index series, the proposed split of
subclasses (sim-allocation), reading the simulated bands and the automatic calls
to the calculation worker.

The worker itself is a separate container. Here it is replaced by a small HTTP
server that honours the same contract: it is told only which client to
recalculate, reads the inputs from the database and writes the outputs with
the owner connection."""
import json
import os
import re
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg2
import pytest

TOKEN = "test-worker-token"
EXCLUDED = [{"product_id": 7, "title": "Realitní fond", "subclass": "Nemovitosti – Přímé nemovitostní fondy",
             "value": 250, "reason": "no_series"}]


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def worker(monkeypatch):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            match = re.fullmatch(r"/projections/clients/(\d+)", self.path)
            calls.append((self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != "Bearer " + TOKEN:
                return self.reply(401, {"detail": "unauthorized"})
            if match is None:
                return self.reply(404, {"detail": "not found"})
            client_id = int(match.group(1))
            conn = psycopg2.connect(os.environ["TEST_DATABASE_URL"])
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("SELECT advisor_id FROM clients WHERE id=%s", (client_id,))
                    advisor = cur.fetchone()[0]
                    cur.execute("SELECT count(*) FROM client_sim_allocations WHERE client_id=%s", (client_id,))
                    has_target = cur.fetchone()[0] > 0
                    cur.execute("SELECT count(*) FROM index_returns")
                    if cur.fetchone()[0] == 0:
                        return self.reply(422, {"detail": "No index returns are available"})
                    cur.execute("DELETE FROM rpt_client_projection WHERE client_id=%s", (client_id,))
                    cur.execute("DELETE FROM rpt_client_projection_info WHERE client_id=%s", (client_id,))
                    cur.execute("""INSERT INTO rpt_client_projection_info
                        (advisor_id, client_id, currency_code, as_of_date, portfolio_value, start_value, covered_share,
                         excluded, horizon_months, simulations, seed, returns_from, returns_to, fee_current,
                         fee_target, has_target, calculated_at)
                        VALUES (%s, %s, 'CZK', CURRENT_DATE, 1250, 1000, 0.8, %s, 2, 5000, 42, '2000-01-01',
                                '2025-12-01', 0.012, %s, %s, clock_timestamp())""",
                                (advisor, client_id, json.dumps(EXCLUDED), 0.01 if has_target else None, has_target))
                    for scenario in ["current"] + (["target"] if has_target else []):
                        for month in range(3):
                            cur.execute("""INSERT INTO rpt_client_projection
                                (advisor_id, client_id, scenario, month_index, value_date, p10, p50, p90)
                                VALUES (%s, %s, %s, %s, CURRENT_DATE + %s * 30, %s, %s, %s)""",
                                        (advisor, client_id, scenario, month, month,
                                         1000 - 10 * month, 1000 + 5 * month, 1000 + 20.5 * month))
            finally:
                conn.close()
            self.reply(200, {"status": "ok"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("WORKER_URL", f"http://127.0.0.1:{server.server_address[1]}/")
    monkeypatch.setenv("WORKER_TOKEN", TOKEN)
    yield calls
    server.shutdown()
    server.server_close()


@pytest.fixture
def cleanup(admin):
    yield
    with admin.cursor() as cur:
        cur.execute("DELETE FROM rpt_client_projection; DELETE FROM rpt_client_projection_info;"
                    "DELETE FROM client_sim_allocations; DELETE FROM index_returns;"
                    "DELETE FROM product_subclasses WHERE code = 'bonds-projection'")


def subclass(admin, code):
    with admin.cursor() as cur:
        cur.execute("SELECT id FROM product_subclasses WHERE code = %s", (code,))
        return cur.fetchone()[0]


def test_index_series_are_listed_and_read_only(api, headers, admin, direct, cleanup):
    actor = headers(1)
    checked(api.get("/index-series"), 401)
    listed = checked(api.get("/index-series", headers=actor))
    codes = {row["code"]: row for row in listed}
    assert len(codes) == 11 and codes["fred_dgs10"]["currency_code"] == "USD"
    assert codes["eurostat_cz_10y"]["months"] == 0 and codes["eurostat_cz_10y"]["first_month"] is None
    assert "Swinkels" in codes["eurostat_cz_10y"]["source"] and "Eurostat" in codes["eurostat_cz_10y"]["licence"]
    # sources whose licence forbids storing the data are not offered at all
    assert not any("nareit" in code or "aqr" in code or "pribor" in code for code in codes)

    with admin.cursor() as cur:
        cur.execute("INSERT INTO index_returns(series, month, return) VALUES "
                    "('fred_dgs10', '2025-01-01', 0.01), ('fred_dgs10', '2025-02-01', -0.02)")
    row = {r["code"]: r for r in checked(api.get("/index-series", headers=actor))}["fred_dgs10"]
    assert (row["first_month"], row["last_month"], row["months"]) == ("2025-01-01", "2025-02-01", 2)

    # The worker loads the returns; the API has no write endpoint, not even for the admin.
    for user in (actor, headers(3)):
        assert api.post("/index-series", headers=user, json={"code": "x"}).status_code == 405
        assert api.put("/index-series/fred_dgs10/returns", headers=user, json=[]).status_code == 404
    # Read through the API; a direct (BI) login reads only the outputs rpt_*.
    for role, expected in (("app_backend", 2), ("bi_one", 0), ("bi_unknown", 0)):
        with direct(role).cursor() as cur:
            cur.execute("SELECT count(*) FROM public.index_returns")
            assert cur.fetchone()[0] == expected
            cur.execute("SELECT count(*) FROM public.index_series")
            assert cur.fetchone()[0] == (11 if expected else 0)
    for advisor in (1, 3):
        conn = direct("app_backend", advisor)
        with conn.cursor() as cur:
            for statement in ("DELETE FROM public.index_returns", "UPDATE public.index_returns SET return = 0.5",
                              "DELETE FROM public.index_series", "UPDATE public.index_series SET licence = 'free'"):
                cur.execute(statement)
                assert cur.rowcount == 0
        for statement in ("INSERT INTO public.index_returns VALUES ('fred_dgs10', '2024-01-01', 0.01)",
                          "INSERT INTO public.index_series VALUES ('mine', 'x', 'CZK', 'x', 'x')"):
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                with direct("app_backend", advisor).cursor() as cur:
                    cur.execute(statement)

    # A subclass may point only at a listed series; the admin manages the subclasses.
    writer = headers(3)
    created = checked(api.post("/product-subclasses", headers=writer, json={
        "product_class_id": 1, "code": "bonds-projection", "name": "Test", "index_series": "fred_dgs10"}))
    assert created["index_series"] == "fred_dgs10"
    path = f"/product-subclasses/{created['id']}"
    checked(api.patch(path, headers=writer, json={"index_series": "nareit_us"}), 409)
    assert checked(api.patch(path, headers=writer, json={"index_series": None}))["index_series"] is None
    checked(api.patch(path, headers=actor, json={"index_series": "fred_dgs10"}), 403)
    checked(api.post("/product-subclasses", headers=writer, json={
        "product_class_id": 999999, "code": "orphan", "name": "Orphan"}), 409)


def test_sim_allocation_belongs_to_the_advisors_client(api, headers, admin, direct, cleanup):
    actor, path = headers(1), "/clients/1/sim-allocation"
    shares, bonds = subclass(admin, "equity_europe"), subclass(admin, "bonds_gov_czk")
    split = [{"product_subclass_id": shares, "weight": "0.6"}, {"product_subclass_id": bonds, "weight": "0.4"}]
    checked(api.get(path), 401)
    assert checked(api.get(path, headers=actor)) == []
    checked(api.delete(path, headers=actor), 404)
    assert api.get("/clients/1/target-allocation", headers=actor).status_code == 404      # old name is gone
    for bad in ([], [{"product_subclass_id": shares, "weight": "0.6"}],                # sum below 1
                [{"product_subclass_id": shares, "weight": "0.6"}, {"product_subclass_id": bonds, "weight": "0.5"}],
                [{"product_subclass_id": shares, "weight": "0.5"}, {"product_subclass_id": shares, "weight": "0.5"}],
                [{"product_subclass_id": shares, "weight": "0"}, {"product_subclass_id": bonds, "weight": "1"}],
                [{"product_subclass_id": shares, "weight": "1.5"}],
                [{"product_subclass_id": shares, "weight": "1", "advisor_id": 2}],
                [{"product_class_id": 1, "weight": "1"}]):                              # classes are no longer used
        checked(api.put(path, headers=actor, json=bad), 422)
    checked(api.put(path, headers=actor, json=[{"product_subclass_id": 999999, "weight": "1"}]), 404)
    # a subclass without an index series cannot be simulated, so it cannot be proposed
    for code in ("real_estate_direct", "crypto_bitcoin", "equity_unclassified"):
        refused = checked(api.put(path, headers=actor, json=[{"product_subclass_id": subclass(admin, code),
                                                               "weight": "1"}]), 422)
        assert refused["detail"] == "A product subclass without an index series cannot be simulated"
    assert checked(api.get(path, headers=actor)) == []

    # Saving works even when no worker is configured; only the outlook stays out of date.
    saved = checked(api.put(path, headers=actor, json=split))
    assert [(r["product_subclass_code"], r["product_class_name"], r["weight"]) for r in saved] == [
        ("equity_europe", "Akcie", "0.6"), ("bonds_gov_czk", "Dluhopisy", "0.4")]
    assert sum(Decimal(r["weight"]) for r in saved) == 1 and saved[0]["client_id"] == 1
    # the whole list is replaced
    replaced = checked(api.put(path, headers=actor, json=[{"product_subclass_id": shares, "weight": "1"}]))
    assert [(r["product_subclass_id"], r["weight"], r["product_subclass_name"]) for r in replaced] == [
        (shares, "1", "Evropa")]
    assert checked(api.get(path, headers=actor)) == replaced

    # other advisors, the admin and other clients have no access
    for stranger in (2, 3):
        other = headers(stranger)
        checked(api.get(path, headers=other), 404)
        checked(api.put(path, headers=other, json=split), 404)
        checked(api.delete(path, headers=other), 404)
    assert checked(api.get("/clients/2/sim-allocation", headers=headers(2))) == []
    with direct("bi_two").cursor() as cur:
        cur.execute("SELECT count(*) FROM public.client_sim_allocations")
        assert cur.fetchone()[0] == 0
    insert = "INSERT INTO public.client_sim_allocations(client_id, product_subclass_id, advisor_id, weight) VALUES "
    for statement in (insert + f"(2, {shares}, 1, 1)", insert + f"(1, {shares}, 2, 1)",
                      "UPDATE public.client_sim_allocations SET advisor_id = 2"):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            with direct("app_backend", 1).cursor() as cur:
                cur.execute(statement)
    # a subclass used in a proposal cannot be deleted from the dictionary; the proposal disappears with the client
    checked(api.put(path, headers=actor, json=split))
    checked(api.delete(f"/product-subclasses/{bonds}", headers=headers(3)), 409)
    client = checked(api.post("/clients", headers=actor, json={"first_name": "Sim", "last_name": "Gone"}))["id"]
    checked(api.put(f"/clients/{client}/sim-allocation", headers=actor, json=split))
    checked(api.delete(f"/clients/{client}", headers=actor))
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM client_sim_allocations WHERE client_id=%s", (client,))
        assert cur.fetchone()[0] == 0
    assert checked(api.delete(path, headers=actor)) == {"message": "Sim allocation deleted"}


def test_api_recalculates_the_outlook_by_itself(api, headers, admin, direct, worker, cleanup):
    actor = headers(1)
    client = checked(api.post("/clients", headers=actor, json={"first_name": "Out", "last_name": "Look"}))["id"]
    path, sim = f"/clients/{client}/reports/projection", f"/clients/{client}/sim-allocation"
    empty = {"info": None, "stale": False, "current": [], "target": []}
    try:
        checked(api.get(path), 401)
        assert api.post(path + "/refresh", headers=actor).status_code in (404, 405)    # no manual refresh
        # Nothing stored: reading asks the worker, which says why it cannot calculate.
        assert checked(api.get(path, headers=actor)) == {**empty, "detail": "No index returns are available"}
        assert worker[-1] == (f"/projections/clients/{client}", "Bearer " + TOKEN)
        with admin.cursor() as cur:
            cur.execute("INSERT INTO index_returns(series, month, return) VALUES ('french_europe', '2025-01-01', 0.01)")

        # Now the first read calculates and returns the result ...
        result = checked(api.get(path, headers=actor))
        assert result["stale"] is False and result["detail"] is None and result["target"] == []
        assert [(p["month_index"], Decimal(p["p10"]), Decimal(p["p50"]), Decimal(p["p90"]))
                for p in result["current"]] == [
            (0, 1000, 1000, 1000), (1, 990, 1005, Decimal("1020.5")), (2, 980, 1010, 1041)]
        assert isinstance(result["current"][0]["p50"], str) and "scenario" not in result["current"][0]
        info = result["info"]
        assert (info["portfolio_value"], info["start_value"], info["covered_share"], info["horizon_months"],
                info["simulations"], info["seed"], info["has_target"], info["fee_current"], info["fee_target"],
                info["currency_code"]) == ("1250", "1000", "0.8", 2, 5000, 42, False, "0.012", None, "CZK")
        assert info["excluded"] == [{**EXCLUDED[0], "value": "250"}]
        # ... and an up-to-date outlook is only read, the worker is left alone.
        calls = len(worker)
        assert checked(api.get(path, headers=actor)) == result
        assert len(worker) == calls

        # Saving or deleting the proposed split recalculates at once.
        checked(api.put(sim, headers=actor, json=[{"product_subclass_id": subclass(admin, "equity_europe"), "weight": "1"}]))
        assert len(worker) == calls + 1
        both = checked(api.get(path, headers=actor))
        assert both["stale"] is False and both["info"]["has_target"] and len(both["target"]) == 3
        assert len(worker) == calls + 1
        checked(api.delete(sim, headers=actor))
        assert len(worker) == calls + 2
        after = checked(api.get(path, headers=actor))
        assert after["stale"] is False and after["info"]["has_target"] is False and after["target"] == []

        # New portfolio outputs (report refresh) are picked up by the next read.
        with admin.cursor() as cur:
            cur.execute("""INSERT INTO rpt_client_allocation
                (advisor_id, client_id, dimension, item_code, item_name, value_czk, weight, as_of_date, refreshed_at)
                VALUES (1, %s, 'class', 'equity', 'Equity', 1, 1, CURRENT_DATE, clock_timestamp())""", (client,))
        calls = len(worker)
        fresh = checked(api.get(path, headers=actor))
        assert len(worker) == calls + 1 and fresh["stale"] is False
        assert fresh["info"]["calculated_at"] > after["info"]["calculated_at"]

        # The saved report keeps the outlook that was shown.
        report = checked(api.post(f"/clients/{client}/saved-reports", headers=actor, json={
            "title": "Outlook", "as_of_date": "2026-09-30", "currency_code": "CZK", "document": {}}))
        snapshot = checked(api.get(f"/clients/{client}/saved-reports/{report['id']}", headers=actor))["source_data"]
        assert snapshot["projection"]["info"]["seed"] == 42 and len(snapshot["projection"]["current"]) == 3

        # Nobody else reads it or makes the worker run, and the API role cannot write it.
        calls = len(worker)
        for stranger in (2, 3):
            checked(api.get(path, headers=headers(stranger)), 404)
            checked(api.put(sim, headers=headers(stranger), json=[{"product_subclass_id": subclass(admin, "equity_europe"), "weight": "1"}]), 404)
        assert len(worker) == calls
        for table in ("rpt_client_projection", "rpt_client_projection_info"):
            for role in ("bi_two", "bi_unknown"):
                with direct(role).cursor() as cur:
                    cur.execute(f"SELECT count(*) FROM public.{table}")
                    assert cur.fetchone()[0] == 0
            with direct("bi_one").cursor() as cur:
                cur.execute(f"SELECT count(*) FROM public.{table} WHERE client_id=%s", (client,))
                assert cur.fetchone()[0] > 0
            conn = direct("app_backend", 1)
            with conn.cursor() as cur:
                for statement in (f"DELETE FROM public.{table}", f"UPDATE public.{table} SET advisor_id = 2"):
                    cur.execute(statement)
                    assert cur.rowcount == 0
                with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute(f"INSERT INTO public.{table} SELECT * FROM public.{table}")
            conn.rollback()

        # Archiving removes the outlook at once and reading does not recalculate it.
        checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": False}))
        calls = len(worker)
        assert checked(api.get(path, headers=actor)) == {**empty, "detail": None}
        assert len(worker) == calls
    finally:
        checked(api.delete(f"/clients/{client}", headers=actor))


def test_worker_failures_do_not_break_the_api(api, headers, admin, worker, monkeypatch, cleanup):
    actor, path, sim = headers(1), "/clients/1/reports/projection", "/clients/1/sim-allocation"
    with admin.cursor() as cur:
        cur.execute("INSERT INTO index_returns(series, month, return) VALUES ('french_europe', '2025-01-01', 0.01)")
    stored = checked(api.get(path, headers=actor))
    assert stored["info"] is not None and stored["stale"] is False

    def broken(url=None, token=None):
        for name, value in (("WORKER_URL", url), ("WORKER_TOKEN", token)):
            if value is not None:
                monkeypatch.setenv(name, value)

    for change, reason in ((dict(token="wrong"), "The calculation worker failed"),
                           (dict(url="http://127.0.0.1:9", token=TOKEN), "The calculation worker is not available"),
                           (dict(url="", token=TOKEN), "The calculation worker is not configured")):
        broken(**change)
        # the proposed split is saved all the same ...
        saved = checked(api.put(sim, headers=actor, json=[{"product_subclass_id": subclass(admin, "equity_europe"), "weight": "1"}]))
        assert len(saved) == 1
        # ... and reading returns the older result, marked as out of date, with the reason
        result = checked(api.get(path, headers=actor))
        assert (result["stale"], result["detail"]) == (True, reason)
        assert result["current"] == stored["current"] and result["info"] == stored["info"]
        checked(api.delete(sim, headers=actor))
        again = checked(api.get(path, headers=actor))
        assert again["stale"] is False and again["detail"] is None          # inputs match the stored result again


def test_holding_allocation_follows_row_level_security(direct, admin):
    # The function runs with the rights of its caller: the owner (worker, report
    # refresh) sees every holding, an advisor or BI role only their own.
    query = "SELECT client_id, dimension, item_code, value_czk FROM public.holding_allocation(ARRAY[1, 2]::bigint[])"
    with admin.cursor() as cur:
        cur.execute(query + " WHERE dimension = 'subclass'")
        assert sorted(cur.fetchall()) == [(1, "subclass", "equity_europe", 110), (2, "subclass", "equity_europe", 220)]
    for role, advisor, clients in (("app_backend", 1, {1}), ("app_backend", 2, {2}), ("app_backend", 3, set()),
                                   ("bi_two", None, {2}), ("bi_unknown", None, set())):
        with direct(role, advisor).cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
            assert {row[0] for row in rows} == clients
            assert {row[1] for row in rows} == ({"region", "currency", "class", "subclass"} if clients else set())
