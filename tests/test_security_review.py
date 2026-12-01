"""Tests of the changes made after the security and functional review.

The file is named so that it runs last: several tests recalculate the report
outputs, which replaces the hand-written rows other test files rely on.
"""
import base64
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import psycopg2
import pytest
from sqlalchemy import event

from app.core import auth, ratelimit
from app.core.database import engine, validate_database_security

ROOT = Path(__file__).resolve().parents[1]
TODAY = date.today().isoformat()


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def login(api, email, password, code=None):
    data = {"username": email, "password": password}
    if code:
        data["totp_code"] = code
    return api.post("/auth/login", data=data)


def run_refresh_script(*args, **env):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/refresh_reports.py"), "--as-of", "2026-09-30", *args],
        env={**os.environ, "OWNER_DATABASE_URL": os.environ["TEST_DATABASE_URL"], **env},
        capture_output=True, text=True, cwd=ROOT)


def refreshed_at(admin, table, client_id):
    with admin.cursor() as cur:
        cur.execute(f"SELECT max(refreshed_at), count(*) FROM public.{table} WHERE client_id=%s", (client_id,))
        return cur.fetchone()


@pytest.fixture
def calculated(admin):
    """Real outputs for the seed clients (Alice = 1, Bob = 2)."""
    with admin.cursor() as cur:
        cur.execute("UPDATE clients SET is_active = true WHERE id IN (1, 2) AND NOT is_active")
        cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")


@pytest.fixture
def book(api, headers, auth_user, admin):
    """A separate advisor with one client, account and calculable holding."""
    actor = headers(auth_user["id"])

    def post(path, payload):
        return checked(api.post(path, headers=actor, json=payload))

    client = post("/clients", {"first_name": "Book", "last_name": "Owner"})["id"]
    account = post(f"/clients/{client}/accounts", {"account_number": "book-1", "currency_code": "CZK"})["id"]
    holding = post(f"/accounts/{account}/account-products", {"product_id": 1, "currency_code": "CZK"})["id"]
    post(f"/account-products/{holding}/flows", [
        {"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-01-01", "value": "1000"}])
    post(f"/account-products/{holding}/valuations", [
        {"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "1100"}])
    result = {"auth": actor, "post": post, "client": client, "account": account, "holding": holding,
              "user": auth_user}
    yield result
    with admin.cursor() as cur:
        cur.execute("SELECT public.delete_client(id) FROM public.clients WHERE advisor_id=%s", (auth_user["id"],))
        cur.execute("DELETE FROM public.client_report_deletions WHERE advisor_id=%s", (auth_user["id"],))


@pytest.fixture
def gbp(admin):
    """A currency without any exchange rate."""
    with admin.cursor() as cur:
        cur.execute("INSERT INTO currencies(code, name) VALUES ('GBP', 'Pound') ON CONFLICT DO NOTHING")
    yield "GBP"
    with admin.cursor() as cur:
        cur.execute("DELETE FROM account_products WHERE currency_code = 'GBP'")
        cur.execute("DELETE FROM account_product_valuations WHERE currency_code = 'GBP'")
        cur.execute("DELETE FROM account_product_flows WHERE currency_code = 'GBP'")
        cur.execute("DELETE FROM assets WHERE currency_code = 'GBP'")
        cur.execute("DELETE FROM currencies WHERE code = 'GBP'")


# ------------------------------------------------- archive / restore of a client
def test_restore_rebuilds_only_the_restored_client(api, headers, admin, calculated):
    alice = headers(1)
    bob_before = refreshed_at(admin, "rpt_portfolio_summary", 2)
    alice_before = refreshed_at(admin, "rpt_portfolio_summary", 1)
    assert bob_before[1] == 1 and alice_before[1] == 1
    checked(api.patch("/clients/1", headers=alice, json={"is_active": False}))
    assert refreshed_at(admin, "rpt_portfolio_summary", 1)[1] == 0
    assert checked(api.get("/clients/1/reports/portfolio", headers=alice)) == []
    time.sleep(0.05)
    checked(api.patch("/clients/1", headers=alice, json={"is_active": True}))
    alice_after = refreshed_at(admin, "rpt_portfolio_summary", 1)
    assert alice_after[1] == 1 and alice_after[0] > alice_before[0]
    for table in ("rpt_portfolio_products", "rpt_product_timeseries", "rpt_portfolio_timeseries",
                  "rpt_client_allocation", "rpt_client_net_worth"):
        assert refreshed_at(admin, table, 1)[1] > 0, table
    # Another advisor's outputs are not touched by Alice's request.
    assert refreshed_at(admin, "rpt_portfolio_summary", 2) == bob_before
    assert Decimal(checked(api.get("/clients/1/reports/portfolio/summary", headers=alice))["end_value"]) == 110


def test_concurrent_restores_do_not_collide(api, headers, admin, calculated):
    actors = {1: headers(1), 2: headers(2)}
    for _ in range(4):
        for client, actor in actors.items():
            checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": False}))
        barrier = threading.Barrier(2)

        def restore(client):
            barrier.wait(timeout=10)
            return api.patch(f"/clients/{client}", headers=actors[client], json={"is_active": True})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(restore, actors))
        assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
        for client in actors:
            assert refreshed_at(admin, "rpt_portfolio_summary", client)[1] == 1


@pytest.mark.parametrize("first", ["restore", "refresh"])
def test_scheduled_refresh_and_restore_wait_for_each_other(admin, direct, calculated, first):
    with admin.cursor() as cur:
        cur.execute("UPDATE clients SET is_active = false WHERE id = 1")
    outcome = {}

    def scheduled():
        conn = psycopg2.connect(os.environ["TEST_DATABASE_URL"])
        try:
            with conn.cursor() as cur:
                cur.execute("CALL public.refresh_metrics('2026-09-30', 'CZK')")
                if first == "refresh":
                    started.set()
                    release.wait(timeout=10)
            conn.commit()
            outcome["refresh"] = "ok"
        except psycopg2.Error as exc:
            outcome["refresh"] = str(exc)
        finally:
            conn.close()

    def restore():
        conn = direct("app_backend", 1)
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE public.clients SET is_active = true WHERE id = 1")
                if first == "restore":
                    started.set()
                    release.wait(timeout=10)
            conn.commit()
            outcome["restore"] = "ok"
        except psycopg2.Error as exc:
            conn.rollback()
            outcome["restore"] = str(exc)

    started, release = threading.Event(), threading.Event()
    leader, follower = (restore, scheduled) if first == "restore" else (scheduled, restore)
    threads = [threading.Thread(target=leader)]
    threads[0].start()
    assert started.wait(timeout=20)
    threads.append(threading.Thread(target=follower))
    threads[1].start()
    time.sleep(0.5)                    # the follower is now waiting for the leader's lock
    assert threads[1].is_alive()
    release.set()
    for thread in threads:
        thread.join(timeout=30)
    assert outcome == {"refresh": "ok", "restore": "ok"}
    assert refreshed_at(admin, "rpt_portfolio_summary", 1)[1] == 1
    assert refreshed_at(admin, "rpt_portfolio_summary", 2)[1] == 1


def test_read_only_login_cannot_block_the_refresh(direct, calculated):
    conn = direct("bi_one")
    with conn.cursor() as cur:
        # What a BI user can hold: an advisory lock and an open read transaction.
        cur.execute("SELECT pg_advisory_lock(8152026)")
        cur.execute("SELECT count(*) FROM public.rpt_portfolio_products")
        run = run_refresh_script()
        assert run.returncode == 0, run.stderr
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute("LOCK TABLE public.rpt_portfolio_products IN SHARE ROW EXCLUSIVE MODE")


# --------------------------------------------- code planted into schema public
def test_refresh_refuses_foreign_code_in_public_schema(admin, direct, calculated):
    with admin.cursor() as cur:
        cur.execute("CREATE ROLE test_planter LOGIN PASSWORD 'crm-local-tests'")
        cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO test_planter")   # the PostgreSQL 13 default
        cur.execute("CREATE TABLE public.test_planted_log(who text)")
        cur.execute("ALTER TABLE public.test_planted_log ENABLE ROW LEVEL SECURITY")
    try:
        # The role is known: the scheduled script refuses to start at all.
        run = run_refresh_script()
        assert run.returncode != 0 and "test_planter" in run.stderr and "refresh ok" not in run.stdout

        planter = direct("test_planter")
        with planter.cursor() as cur:
            cur.execute("""CREATE FUNCTION public.abs(numeric) RETURNS numeric LANGUAGE plpgsql AS $$
                BEGIN INSERT INTO public.test_planted_log VALUES (current_user); RETURN pg_catalog.abs($1); END $$""")
        planter.commit()
        # Even when the administrator overrides the first check, the database
        # stops the calculation before any planted function can run.
        for arguments, environment in ((["--allow-public-create"], {}), ([], {"ALLOW_PUBLIC_SCHEMA_CREATE": "true"})):
            run = run_refresh_script(*arguments, **environment)
            assert run.returncode != 0 and "public.abs(numeric)" in run.stderr, run.stderr
        with admin.cursor() as cur:
            with pytest.raises(psycopg2.errors.InsufficientPrivilege, match="abs"):
                cur.execute("CALL public.refresh_reports()")
        # The client restore runs the same procedure with the owner's rights.
        conn = direct("app_backend", 1)
        with conn.cursor() as cur:
            cur.execute("UPDATE public.clients SET is_active = false WHERE id = 1")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("UPDATE public.clients SET is_active = true WHERE id = 1")
        conn.rollback()
        with admin.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.test_planted_log")
            assert cur.fetchone()[0] == 0

            # Without the function the old search_path of the script would
            # have been the only problem; the session now puts pg_catalog first.
            cur.execute("DROP FUNCTION public.abs(numeric)")
        assert run_refresh_script("--allow-public-create").returncode == 0
    finally:
        with admin.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS public.abs(numeric)")
            cur.execute("DROP TABLE public.test_planted_log")
            cur.execute("REVOKE ALL ON SCHEMA public FROM test_planter")
            cur.execute("DROP ROLE test_planter")
    assert run_refresh_script().returncode == 0


def test_refresh_accepts_code_of_owner_members(admin, direct, calculated):
    # A procedure owned by a member of the table owner's role is trusted.
    with admin.cursor() as cur:
        cur.execute("SELECT relowner::regrole::text FROM pg_class WHERE oid = 'public.rpt_portfolio_products'::regclass")
        owner = cur.fetchone()[0]
        cur.execute("CREATE ROLE test_member LOGIN PASSWORD 'crm-local-tests'")
        cur.execute(f"GRANT {owner} TO test_member")
    try:
        member = direct("test_member")
        with member.cursor() as cur:
            cur.execute("CREATE PROCEDURE public.test_member_procedure() LANGUAGE sql AS 'SELECT 1'")
        member.commit()
        run = run_refresh_script()
        assert run.returncode == 0, run.stderr

        with admin.cursor() as cur:
            cur.execute(f"REVOKE {owner} FROM test_member")
        run = run_refresh_script()
        assert run.returncode != 0 and "public.test_member_procedure() (test_member)" in run.stderr, run.stderr
    finally:
        with admin.cursor() as cur:
            cur.execute("DROP PROCEDURE IF EXISTS public.test_member_procedure()")
            cur.execute("DROP ROLE test_member")
    assert run_refresh_script().returncode == 0


def test_startup_rejects_create_right_and_owner_connection(admin, monkeypatch):
    with admin.cursor() as cur:
        cur.execute("GRANT CREATE ON SCHEMA public TO app_backend")
        try:
            with pytest.raises(RuntimeError, match="create objects in schema public"):
                validate_database_security()
            monkeypatch.setenv("ALLOW_PUBLIC_SCHEMA_CREATE", "true")
            validate_database_security()
            monkeypatch.delenv("ALLOW_PUBLIC_SCHEMA_CREATE")
        finally:
            cur.execute("REVOKE CREATE ON SCHEMA public FROM app_backend")
    validate_database_security()
    monkeypatch.setenv("OWNER_DATABASE_URL", "postgresql://owner:secret@db/FincareDB")
    with pytest.raises(RuntimeError, match="OWNER_DATABASE_URL"):
        validate_database_security()


def test_refresh_procedures_pin_their_search_path(admin):
    with admin.cursor() as cur:
        cur.execute("""SELECT proname, proconfig FROM pg_proc
                       WHERE pronamespace = 'public'::regnamespace AND (prosecdef
                             OR proname IN ('refresh_metrics', 'refresh_reports', 'assert_refresh_allowed'))""")
        rows = dict(cur.fetchall())
    assert {"refresh_metrics", "refresh_reports", "refresh_my_reports", "clients_active_changed",
            "client_report_deleted", "current_advisor_id", "app_login_user"} <= set(rows)
    for name, config in rows.items():
        path = next(item for item in config if item.startswith("search_path="))
        assert path.startswith("search_path=pg_catalog"), (name, path)
    assert "search_path=pg_catalog,public" in (ROOT / "scripts/refresh_reports.py").read_text()


# ------------------------------------------------------- refresh on request
def test_advisor_refreshes_own_reports(api, headers, admin, direct, calculated, book, monkeypatch):
    actor, client = book["auth"], book["client"]
    assert checked(api.get(f"/clients/{client}/reports/portfolio/summary", headers=actor)) is None
    bob_before = refreshed_at(admin, "rpt_portfolio_summary", 2)

    checked(api.post("/reports/refresh"), 401)
    checked(api.post("/reports/refresh?currency=czk", headers=actor), 422)
    checked(api.post("/reports/refresh?currency=XXX", headers=actor), 404)
    result = checked(api.post("/reports/refresh", headers=actor))
    assert result == {"currency_code": "CZK", "as_of_date": TODAY, "calculated_holdings": 1, "skipped_holdings": 0}
    summary = checked(api.get(f"/clients/{client}/reports/portfolio/summary", headers=actor))
    assert (Decimal(summary["end_value"]), Decimal(summary["deposits"]), summary["as_of_date"]) == (1100, 1000, TODAY)
    assert Decimal(summary["twr"]) == Decimal("0.1")
    assert len(checked(api.get(f"/clients/{client}/reports/portfolio/graph", headers=actor))) == 2
    # Data entered now are in the report after the next refresh.
    book["post"](f"/account-products/{book['holding']}/valuations", [
        {"currency_code": "CZK", "valuation_date": "2026-10-31", "value": "1200"}])
    checked(api.post("/reports/refresh", headers=actor))
    assert Decimal(checked(api.get(f"/clients/{client}/reports/portfolio/summary", headers=actor))["end_value"]) == 1200
    # Nobody else's outputs or metrics were recalculated.
    assert refreshed_at(admin, "rpt_portfolio_summary", 2) == bob_before
    with admin.cursor() as cur:
        cur.execute("SELECT DISTINCT advisor_id FROM account_product_metrics WHERE as_of_date = CURRENT_DATE")
        assert cur.fetchall() == [(book["user"]["id"],)]

    # The function serves the API only and always works for the logged-in advisor.
    for role in ("bi_one", "bi_unknown"):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            with direct(role).cursor() as cur:
                cur.execute("SELECT public.refresh_my_reports('CZK')")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct("app_backend", 999).cursor() as cur:
            cur.execute("SELECT public.refresh_my_reports('CZK')")
    with pytest.raises(psycopg2.Error):
        with direct("app_backend", 1).cursor() as cur:
            cur.execute("CALL public.refresh_metrics(CURRENT_DATE, 'CZK', 2)")

    monkeypatch.setattr(ratelimit, "REFRESH_COOLDOWN", 60)
    monkeypatch.setattr(ratelimit, "_last_refresh", {})
    checked(api.post("/reports/refresh", headers=actor))
    again = api.post("/reports/refresh", headers=actor)
    assert again.status_code == 429 and int(again.headers["retry-after"]) > 0
    checked(api.post("/reports/refresh", headers=headers(3)))       # another advisor is not slowed down


def test_skipped_holdings_are_reported(api, headers, direct, gbp, book):
    actor, client, post = book["auth"], book["client"], book["post"]
    if True:
        account = f"/accounts/{book['account']}/account-products"
        no_rate = post(account, {"product_id": 1, "currency_code": "GBP"})["id"]
        post(f"/account-products/{no_rate}/flows", [
            {"currency_code": "GBP", "flow_type_id": 1, "flow_date": "2026-01-01", "value": "10"}])
        post(f"/account-products/{no_rate}/valuations", [
            {"currency_code": "GBP", "valuation_date": "2026-09-30", "value": "11"}])
        no_valuation = post(account, {"product_id": 1, "currency_code": "CZK"})["id"]
        post(f"/account-products/{no_valuation}/flows", [
            {"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-01-01", "value": "10"}])
        empty = post(account, {"product_id": 1, "currency_code": "CZK"})["id"]
        outside = post(account, {"product_id": 1, "currency_code": "CZK", "is_in_portfolio": False})["id"]

        result = checked(api.post("/reports/refresh", headers=actor))
        assert (result["calculated_holdings"], result["skipped_holdings"]) == (1, 4)
        issues = checked(api.get(f"/clients/{client}/reports/issues", headers=actor))
        assert {row["account_product_id"]: row["issue"] for row in issues} == {
            no_rate: "missing_rate", no_valuation: "no_valuation", empty: "no_data"}
        assert {(row["severity"], row["detail"]) for row in issues} == {("error", None)}
        assert outside not in {row["account_product_id"] for row in issues}    # not part of the portfolio
        assert issues[0]["product_title"] and issues[0]["account_id"] == book["account"]
        assert issues[0]["client_id"] == client and issues[0]["client_name"]
        assert issues[0]["as_of_date"] == TODAY
        # The report itself contains only the holding that could be calculated.
        products = checked(api.get(f"/clients/{client}/reports/portfolio", headers=actor))
        assert [row["account_product_id"] for row in products] == [book["holding"]]

        # Fixed data disappear from the list, deleted holdings too.
        post(f"/account-products/{no_valuation}/valuations", [
            {"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "12"}])
        checked(api.delete(f"/account-products/{empty}", headers=actor))
        checked(api.post("/reports/refresh", headers=actor))
        issues = checked(api.get(f"/clients/{client}/reports/issues", headers=actor))
        assert {row["account_product_id"] for row in issues} == {no_rate}

        for other in (1, 3):
            checked(api.get(f"/clients/{client}/reports/issues", headers=headers(other)), 404)
        checked(api.get(f"/clients/{client}/reports/issues"), 401)
        # Directly in the database: own rows only, read-only. The list of holdings
        # keeps the one outside the portfolio, the output for the report does not.
        for advisor, expected in ((book["user"]["id"], [2, 1]), (1, [0, 0])):
            with direct("app_backend", advisor).cursor() as cur:
                counts = []
                for table in ("account_product_issues", "rpt_calc_issues"):
                    cur.execute(f"SELECT count(*) FROM public.{table} WHERE advisor_id = %s",
                                (book["user"]["id"],))
                    counts.append(cur.fetchone()[0])
                assert counts == expected
        conn = direct("app_backend", book["user"]["id"])
        with conn.cursor() as cur:
            for table in ("account_product_issues", "rpt_calc_issues"):
                cur.execute(f"DELETE FROM public.{table}")
                assert cur.rowcount == 0
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("""INSERT INTO public.account_product_issues
                    (advisor_id, account_product_id, currency_code, as_of_date, issue)
                    VALUES (%s, %s, 'CZK', CURRENT_DATE, 'no_data')""", (book["user"]["id"], book["holding"]))
        conn.rollback()


# --------------------------------------------- assets, liabilities, net worth
def test_net_worth_outputs(api, headers, direct, gbp, book):
    actor, client, post = book["auth"], book["client"], book["post"]
    coowner = post("/clients", {"first_name": "Second", "last_name": "Owner"})["id"]
    if True:
        house = post(f"/clients/{client}/assets", {
            "title": "House", "currency_code": "CZK", "asset_subclass_id": 1, "purchase_value": "3000000",
            "purchase_date": "2020-05-01"})["id"]
        post(f"/assets/{house}/valuations", [
            {"currency_code": "CZK", "valuation_date": "2025-01-01", "value": "3500000"},
            {"currency_code": "CZK", "valuation_date": "2026-06-30", "value": "4000000"}])
        checked(api.put(f"/assets/{house}/owners", headers=actor, json=[
            {"client_id": client, "ownership_share": "0.5"}, {"client_id": coowner, "ownership_share": "0.5"}]))
        # No valuation: the purchase price in EUR, converted with the last rate up to the
        # purchase day (25 on 2026-01-01; a rate may be at most 7 days old, see calc.sql).
        car = post(f"/clients/{client}/assets", {
            "title": "Car", "currency_code": "EUR", "asset_subclass_id": 1, "purchase_value": "20000",
            "purchase_date": "2026-01-05"})["id"]
        # A currency without any exchange rate cannot be converted.
        painting = post(f"/clients/{client}/assets", {
            "title": "Painting", "currency_code": "GBP", "asset_subclass_id": 1, "purchase_value": "500"})["id"]
        mortgage = post(f"/clients/{client}/liabilities", {
            "title": "Mortgage", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "2000000",
            "start_date": "2020-05-01", "collateral_asset_id": house})["id"]
        post(f"/liabilities/{mortgage}/balances", {"balance_date": "2026-06-30", "balance": "1500000"})
        loan = post(f"/clients/{client}/liabilities", {
            "title": "Loan", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "100000"})["id"]

        checked(api.post("/reports/refresh", headers=actor))
        assets = {row["asset_id"]: row for row in checked(api.get(f"/clients/{client}/reports/assets", headers=actor))}
        assert (assets[house]["value"], assets[house]["value_date"], assets[house]["value_source"]) == (
            "2000000.00", "2026-06-30", "valuation")
        assert (assets[house]["ownership_share"], assets[house]["asset_subclass_name"]) == ("0.5", "House")
        assert (assets[car]["value"], assets[car]["value_source"]) == ("500000.00", "purchase")
        assert assets[painting]["value"] is None
        debts = {row["liability_id"]: row
                 for row in checked(api.get(f"/clients/{client}/reports/liabilities", headers=actor))}
        assert (debts[mortgage]["balance"], debts[mortgage]["balance_source"]) == ("1500000.00", "balance")
        assert (debts[loan]["balance"], debts[loan]["balance_source"]) == ("100000.00", "principal")

        worth = checked(api.get(f"/clients/{client}/reports/net-worth", headers=actor))
        assert {key: worth[key] for key in (
            "investments_value", "assets_value", "liabilities_value", "net_worth",
            "asset_count", "liability_count", "unconverted_count", "as_of_date", "client_name")} == {
            "investments_value": "1100.00", "assets_value": "2500000.00", "liabilities_value": "1600000.00",
            "net_worth": "901100.00", "asset_count": 3, "liability_count": 2, "unconverted_count": 1,
            "as_of_date": TODAY, "client_name": "Book Owner"}
        # The co-owner has only his half of the house.
        other = checked(api.get(f"/clients/{coowner}/reports/net-worth", headers=actor))
        assert (other["net_worth"], other["asset_count"], other["liability_count"]) == ("2000000.00", 1, 0)
        assert checked(api.get(f"/clients/{client}/reports/net-worth?currency=USD", headers=actor)) is None

        # Access: nobody else, neither through the API nor directly.
        for path in ("net-worth", "assets", "liabilities"):
            checked(api.get(f"/clients/{client}/reports/{path}"), 401)
            for stranger in (1, 3):
                checked(api.get(f"/clients/{client}/reports/{path}", headers=headers(stranger)), 404)
        for table in ("rpt_client_assets", "rpt_client_liabilities", "rpt_client_net_worth"):
            for role in ("bi_one", "bi_two", "bi_unknown"):
                with direct(role).cursor() as cur:
                    cur.execute(f"SELECT count(*) FROM public.{table} WHERE advisor_id = %s", (book["user"]["id"],))
                    assert cur.fetchone()[0] == 0, (table, role)
            conn = direct("app_backend", book["user"]["id"])
            with conn.cursor() as cur:
                cur.execute(f"DELETE FROM public.{table}")
                assert cur.rowcount == 0                       # outputs are read-only for the API
                with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute(f"INSERT INTO public.{table} SELECT * FROM public.{table} LIMIT 1")
            conn.rollback()

        # Archiving removes the outputs at once, restoring brings them back.
        checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": False}))
        assert checked(api.get(f"/clients/{client}/reports/net-worth", headers=actor)) is None
        assert checked(api.get(f"/clients/{client}/reports/assets", headers=actor)) == []
        checked(api.patch(f"/clients/{client}", headers=actor, json={"is_active": True}))
        assert checked(api.get(f"/clients/{client}/reports/net-worth", headers=actor))["net_worth"] == "901100.00"
        # A deleted asset leaves its detail row immediately (cascade).
        checked(api.delete(f"/assets/{car}", headers=actor))
        assert car not in {row["asset_id"]
                           for row in checked(api.get(f"/clients/{client}/reports/assets", headers=actor))}


# ------------------------------------------------------------ saved reports
def test_saved_report_keeps_database_snapshot_and_deletion_trace(api, headers, admin, direct, book, monkeypatch):
    from app.routers import report_storage

    actor, client = book["auth"], book["client"]
    checked(api.post("/reports/refresh", headers=actor))
    base = f"/clients/{client}/saved-reports"
    pdf = b"%PDF-1.7\n" + os.urandom(2048)
    body = {"title": "Q3", "as_of_date": "2026-09-30", "currency_code": "CZK",
            "document": {"summary": {"end_value": "999999"}},          # whatever the frontend claims
            "pdf_base64": base64.b64encode(pdf).decode()}
    saved = checked(api.post(base, headers=actor, json=body))
    assert saved["pdf_sha256"] == sha256(pdf).hexdigest()
    plain = checked(api.post(base, headers=actor, json={k: v for k, v in body.items() if k != "pdf_base64"}))
    assert plain["pdf_sha256"] is None
    # The client cannot supply the snapshot.
    checked(api.post(base, headers=actor, json={**body, "source_data": {}}), 422)

    detail = checked(api.get(f"{base}/{saved['id']}", headers=actor))
    snapshot = detail["source_data"]
    assert set(snapshot) == {"currency_code", "summary", "products", "allocation", "net_worth",
                             "assets", "liabilities", "issues", "projection"}
    assert Decimal(snapshot["summary"]["end_value"]) == 1100 and snapshot["net_worth"]["net_worth"] == "1100.00"
    assert [row["account_product_id"] for row in snapshot["products"]] == [book["holding"]]
    assert detail["document"] == body["document"]
    assert "source_data" not in checked(api.get(base, headers=actor))[0]

    # Quota of stored PDFs per advisor.
    monkeypatch.setattr(report_storage, "PDF_QUOTA_BYTES", len(pdf) + 100)
    checked(api.post(base, headers=actor, json=body), 413)
    checked(api.post(base, headers=actor, json={k: v for k, v in body.items() if k != "pdf_base64"}))
    monkeypatch.setattr(report_storage, "PDF_QUOTA_BYTES", 0)

    assert checked(api.get("/saved-reports/deletions", headers=actor)) == []
    checked(api.get("/saved-reports/deletions"), 401)
    checked(api.delete(f"{base}/{saved['id']}", headers=actor))
    trace = checked(api.get("/saved-reports/deletions", headers=actor))
    assert len(trace) == 1 and trace[0]["report_id"] == saved["id"]
    assert trace[0]["pdf_sha256"] == sha256(pdf).hexdigest() and len(trace[0]["document_sha256"]) == 64
    assert (trace[0]["deleted_by"], trace[0]["deleted_with_client"], trace[0]["client_id"]) == (
        book["user"]["id"], False, client)
    assert "title" not in trace[0]                              # no personal data in the trace

    # Reports that disappear with their client are traced as well.
    checked(api.delete(f"/clients/{client}", headers=actor))
    trace = checked(api.get("/saved-reports/deletions", headers=actor))
    assert len(trace) == 3 and [row["deleted_with_client"] for row in trace].count(True) == 2
    assert checked(api.get("/saved-reports/deletions?limit=1", headers=actor))[0]["report_id"] == trace[0]["report_id"]

    # The trace is private and cannot be written or removed by the API role.
    mine = {row["report_id"] for row in trace}
    for stranger in (1, 3):
        theirs = checked(api.get("/saved-reports/deletions?limit=10000", headers=headers(stranger)))
        assert not mine & {row["report_id"] for row in theirs}
    with direct("bi_one").cursor() as cur:
        cur.execute("SELECT count(*) FROM public.client_report_deletions WHERE report_id = ANY (%s)", (list(mine),))
        assert cur.fetchone()[0] == 0
    conn = direct("app_backend", book["user"]["id"])
    with conn.cursor() as cur:
        for statement in ("DELETE FROM public.client_report_deletions",
                          "UPDATE public.client_report_deletions SET deleted_at = now()"):
            cur.execute(statement)
            assert cur.rowcount == 0
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute("""INSERT INTO public.client_report_deletions
                (report_id, client_id, advisor_id, created_by, as_of_date, currency_code, created_at,
                 document_sha256, deleted_with_client)
                VALUES (999999, 1, %s, 1, CURRENT_DATE, 'CZK', now(), 'x', false)""", (book["user"]["id"],))
    conn.rollback()


def test_large_upload_needs_a_valid_session_before_the_body_is_read(api, headers, monkeypatch):
    from starlette.requests import Request

    read = []
    original = Request.body

    async def spy(self):
        data = await original(self)
        read.append(len(data))
        return data

    monkeypatch.setattr(Request, "body", spy)
    pdf = b"%PDF-1.7\n" + bytes(3 * 1024 * 1024)
    body = {"title": "Big", "as_of_date": "2026-09-30", "currency_code": "CZK", "document": {},
            "pdf_base64": base64.b64encode(pdf).decode()}
    for bad in ({}, {"Authorization": "Bearer " + "a" * 43}, {"Authorization": "Basic abc"}):
        response = api.post("/clients/1/saved-reports", headers=bad, json=body)
        assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
        assert read == []                                        # refused without reading the body
    saved = checked(api.post("/clients/1/saved-reports", headers=headers(1), json=body))
    assert saved["has_pdf"] and read and read[0] > 3 * 1024 * 1024
    checked(api.delete(f"/clients/1/saved-reports/{saved['id']}", headers=headers(1)))
    # A small request still gets the ordinary answer, and other paths keep the 2 MiB limit.
    small = {**body, "pdf_base64": None}
    checked(api.post("/clients/1/saved-reports", json=small), 401)
    checked(api.post("/clients", headers=headers(1), json={"first_name": "A", "last_name": "B", "note": body["pdf_base64"]}), 413)


# -------------------------------------------------------------------- login
def test_one_address_cannot_lock_an_account(api, admin, auth_user, monkeypatch):
    monkeypatch.setattr(ratelimit, "ACCOUNT_LIMIT", 5)
    monkeypatch.setattr(ratelimit, "_account_failures", type(ratelimit._account_failures)(
        ratelimit._account_failures.default_factory))

    def credentials():
        with admin.cursor() as cur:
            cur.execute("SELECT failed_attempts, locked_until FROM user_credentials WHERE user_id=%s",
                        (auth_user["id"],))
            return cur.fetchone()

    for _ in range(5):
        assert login(api, auth_user["email"], "wrong").status_code == 401
    # The address is refused from now on, also with the right password ...
    for password in ("wrong", auth_user["password"]):
        blocked = login(api, auth_user["email"].upper(), password)
        assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    # ... but the account itself is far from the lock (20 points) ...
    assert credentials() == (5, None)
    # ... so its owner logs in from elsewhere (another address = another counter).
    ratelimit._account_failures.clear()
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 200
    assert credentials() == (0, None)

    # An unknown e-mail behaves the same, so the limit does not reveal which accounts exist.
    for _ in range(5):
        assert login(api, "nobody@test.local", "x").status_code == 401
    assert login(api, "nobody@test.local", "x").status_code == 429
    # A successful login clears the counter of the address.
    for _ in range(4):
        assert login(api, auth_user["email"], "wrong").status_code == 401
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 200
    for _ in range(4):
        assert login(api, auth_user["email"], "wrong").status_code == 401
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 200


def test_locked_account_costs_the_same_as_a_password_check(api, admin, auth_user, monkeypatch):
    with admin.cursor() as cur:
        cur.execute("UPDATE user_credentials SET failed_attempts=20, locked_until=now()+interval '10 minutes' "
                    "WHERE user_id=%s", (auth_user["id"],))
    calls = []
    original = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda *args: calls.append(args[1]) or original(*args))
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 401
    assert calls == [auth.DUMMY_PASSWORD_HASH]                   # a hash was computed, not the real one


def test_me_and_sliding_session(api, admin, auth_user):
    with admin.cursor() as cur:      # the session may be older than this test's password
        cur.execute("UPDATE user_credentials SET password_changed_at = now() - interval '2 days' WHERE user_id=%s",
                    (auth_user["id"],))
    token = login(api, auth_user["email"], auth_user["password"]).json()
    actor = {"Authorization": "Bearer " + token["access_token"]}
    checked(api.get("/auth/me"), 401)
    me = api.get("/auth/me", headers=actor)
    assert me.headers["cache-control"] == "no-store"
    assert {k: v for k, v in checked(me).items() if k != "session_expires_at"} == {
        "id": auth_user["id"], "email": auth_user["email"], "is_admin": False, "totp_enabled": False}
    assert checked(api.get("/auth/me", headers={"Authorization": "Bearer " + _token(3)}))["is_admin"] is True

    def session(**changes):
        with admin.cursor() as cur:
            for column, value in changes.items():
                cur.execute(f"UPDATE user_sessions SET {column} = now() + %s WHERE user_id=%s",
                            (value, auth_user["id"]))
            cur.execute("SELECT expires_at - now(), created_at FROM user_sessions WHERE user_id=%s",
                        (auth_user["id"],))
            return cur.fetchone()

    # A fresh session is not written on every request.
    before = session()[0]
    response = api.get("/clients", headers=actor)
    assert session()[0] <= before
    assert datetime.fromisoformat(response.headers["x-session-expires-at"]) > datetime.now(timezone.utc)
    # In the second half of the idle time a request moves the end forward again.
    session(expires_at=timedelta(minutes=10))
    response = api.get("/clients", headers=actor)
    assert timedelta(minutes=59) < session()[0] <= timedelta(minutes=60)
    assert datetime.fromisoformat(response.headers["x-session-expires-at"]) - datetime.now(timezone.utc) > timedelta(minutes=59)
    assert datetime.fromisoformat(checked(api.get("/auth/me", headers=actor))["session_expires_at"]) \
        - datetime.now(timezone.utc) > timedelta(minutes=59)
    # ... but never past the absolute lifetime counted from the login.
    session(created_at=-timedelta(hours=auth.SESSION_MAX_HOURS, minutes=-20), expires_at=timedelta(minutes=5))
    checked(api.get("/clients", headers=actor))
    assert timedelta(minutes=19) < session()[0] <= timedelta(minutes=20)
    session(expires_at=timedelta(minutes=1))
    checked(api.get("/clients", headers=actor))
    assert timedelta(minutes=19) < session()[0] <= timedelta(minutes=20)
    # An expired session stays expired.
    session(expires_at=-timedelta(seconds=1))
    checked(api.get("/clients", headers=actor), 401)
    assert session()[0] < timedelta(0)


def _token(user_id):
    from app.core.auth import issue_session
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        token = issue_session(db, user_id)["access_token"]
        db.commit()
    return token


# --------------------------------------------------------------- validation
def test_new_input_rules(api, headers):
    actor = headers(1)
    person = {"first_name": "Val", "last_name": "Idation"}
    for bad in ({"email": "not an e-mail"}, {"email": "a@b"}, {"email": ""}, {"email": "a@b.cz "},
                {"phone": "abc"}, {"phone": "12"}, {"phone": ""}, {"phone": "+420 777 123 456 doma"}):
        checked(api.post("/clients", headers=actor, json={**person, **bad}), 422)
        checked(api.patch("/clients/1", headers=actor, json=bad), 422)
    created = checked(api.post("/clients", headers=actor, json={
        **person, "email": "Jan.Novak+test@example.co.uk", "phone": "+420 777 123 456"}))
    checked(api.patch(f"/clients/{created['id']}", headers=actor, json={"phone": "(02) 1234-5678", "email": None}))
    checked(api.delete(f"/clients/{created['id']}", headers=actor))

    asset = {"title": "Rule", "currency_code": "CZK", "asset_subclass_id": 1, "purchase_value": "1"}
    checked(api.post("/clients/1/assets", headers=actor, json={**asset, "purchase_value": "-1"}), 422)
    checked(api.patch("/assets/1", headers=actor, json={"purchase_value": "-0.01"}), 422)
    checked(api.patch("/assets/1", headers=actor, json={"purchase_value": "100"}))

    loan = {"title": "Rule", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "1"}
    for bad in ({"interest_rate": "-0.01"}, {"monthly_payment": "-1"},
                {"start_date": "2026-01-01", "maturity_date": "2025-12-31"},
                {"start_date": "2026-01-01", "fixation_end_date": "2020-01-01"}):
        checked(api.post("/clients/1/liabilities", headers=actor, json={**loan, **bad}), 422)
    created = checked(api.post("/clients/1/liabilities", headers=actor, json={
        **loan, "interest_rate": "0", "monthly_payment": "0", "start_date": "2026-01-01",
        "maturity_date": "2056-01-01", "fixation_end_date": "2026-01-01"}))
    path = f"/liabilities/{created['id']}"
    # A PATCH of one date is compared with the stored one.
    checked(api.patch(path, headers=actor, json={"maturity_date": "2025-06-01"}), 422)
    checked(api.patch(path, headers=actor, json={"start_date": "2057-01-01"}), 422)
    assert checked(api.get(path, headers=actor))["maturity_date"] == "2056-01-01"
    checked(api.patch(path, headers=actor, json={"start_date": None}))
    checked(api.patch(path, headers=actor, json={"maturity_date": "2000-01-01"}))
    checked(api.delete(path, headers=actor))

    # An identifier beyond BIGINT is a bad value, not a server error.
    huge = "9" * 30
    checked(api.delete(f"/clients/{huge}", headers=actor), 422)
    checked(api.get(f"/clients/{huge}", headers=actor), 404)


def test_dates_in_the_url_follow_the_same_rules(api, headers, admin):
    reader, writer = headers(1), headers(3)
    future = (date.today() + timedelta(days=3)).isoformat()
    for bad in ("9999-12-31", "0001-01-01", "1899-12-31", future, "2026-02-30"):
        checked(api.put(f"/currencies/EUR/exchange-rates/{bad}", headers=writer, json={"rate": "25"}), 422)
        for kind, component in (("subclass", "1"), ("region", "1"), ("currency", "CZK")):
            checked(api.put(f"/products/2/{kind}-weights/{component}/{bad}", headers=reader,
                            json={"weight": "0.5"}), 422)
    checked(api.put(f"/currencies/EUR/exchange-rates/{TODAY}", headers=writer, json={"rate": "25"}))
    checked(api.delete(f"/currencies/EUR/exchange-rates/{TODAY}", headers=writer))
    # A row stored before the rule existed can still be removed. The database
    # has the same rule now (sql/upgrade.sql); for older rows that break it the
    # rule stays NOT VALID, which is what the test sets up here.
    rules = (("exchange_rates", "exchange_rates_rate_date_valid", "rate_date"),
             ("product_region_weights", "product_region_weights_as_of_date_valid", "as_of_date"))
    with admin.cursor() as cur:
        for table, rule, _ in rules:
            cur.execute(f"ALTER TABLE {table} DROP CONSTRAINT {rule}")
        cur.execute("INSERT INTO exchange_rates(currency_code, rate_date, rate) VALUES ('EUR', '9999-12-31', 1)")
        cur.execute("INSERT INTO product_region_weights(product_id, region_id, as_of_date, weight) "
                    "VALUES (2, 1, '9999-12-31', 1)")
        for table, rule, column in rules:
            cur.execute(f"ALTER TABLE {table} ADD CONSTRAINT {rule} "
                        f"CHECK ({column} BETWEEN DATE '1900-01-01' AND CURRENT_DATE + 1) NOT VALID")
    checked(api.delete("/currencies/EUR/exchange-rates/9999-12-31", headers=writer))
    checked(api.delete("/products/2/region-weights/1/9999-12-31", headers=reader))
    with admin.cursor() as cur:
        for table, rule, _ in rules:
            cur.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {rule}")


def test_flow_amount_rule_follows_the_flow_type(api, headers):
    actor, writer = headers(1), headers(3)
    types = {row["code"]: row["id"] for row in checked(api.get("/flow-types", headers=actor))}
    for code, direction in (("dividend", "income"), ("fee", "none")):
        if code not in types:
            types[code] = checked(api.post("/flow-types", headers=writer, json={
                "code": code, "name": code, "direction": direction}))["id"]
    flows = "/account-products/1/flows"
    row = {"currency_code": "CZK", "flow_date": "2026-03-01"}
    try:
        checked(api.post(flows, headers=actor, json=[{**row, "flow_type_id": types["dividend"], "value": "-1"}]), 422)
        # Types the calculation ignores keep their sign.
        created = checked(api.post(flows, headers=actor, json=[
            {**row, "flow_type_id": types["fee"], "value": "-12.5"},
            {**row, "flow_type_id": types["dividend"], "value": "3"}]))
        assert [item["value"] for item in created] == ["-12.5", "3"]
        fee, dividend = (item["id"] for item in created)
        # The rule is checked on the resulting row: the type may change as well.
        checked(api.patch(flows, headers=actor, json=[{"id": fee, "flow_type_id": types["deposit"]}]), 422)
        checked(api.patch(flows, headers=actor, json=[{"id": dividend, "value": "4"}, {"id": fee, "value": "-1"}]))
        checked(api.patch(flows, headers=actor, json=[
            {"id": fee, "flow_type_id": types["deposit"], "value": "5"}]))
        checked(api.request("DELETE", flows, headers=actor, json={"ids": [fee, dividend]}))
    finally:
        for code in ("dividend", "fee"):
            api.delete(f"/flow-types/{types[code]}", headers=writer)


def test_bulk_writes_do_not_query_row_by_row(api, headers):
    actor, statements, created = headers(1), [], []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.split()[0])

    flows = "/account-products/1/flows"
    rows = [{"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2025-05-05", "value": str(i + 1)}
            for i in range(300)]
    event.listen(engine, "before_cursor_execute", count)
    try:
        created = checked(api.post(flows, headers=actor, json=rows))
        assert len(statements) < 15, len(statements)
        assert [item["value"] for item in created] == [row["value"] for row in rows]
        assert all(item["id"] and item["created_at"] and item["account_product_id"] == 1 for item in created)
        statements.clear()
        updated = checked(api.patch(flows, headers=actor, json=[
            {"id": item["id"], "source": "bulk"} for item in created]))
        assert len(statements) < 15, len(statements)
        assert {item["source"] for item in updated} == {"bulk"} and len(updated) == 300
        statements.clear()
        dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(300)]
        for path, extra in (("/account-products/1/valuations", {}), ("/assets/1/valuations", {})):
            made = checked(api.post(path, headers=actor, json=[
                {"currency_code": "CZK", "valuation_date": day, "value": "1", **extra} for day in dates]))
            assert len(statements) < 15, (path, len(statements))
            assert [item["valuation_date"] for item in made] == dates and all(item["created_at"] for item in made)
            statements.clear()
            checked(api.request("DELETE", path, headers=actor, json={"ids": [item["id"] for item in made]}))
            statements.clear()
    finally:
        event.remove(engine, "before_cursor_execute", count)
        checked(api.request("DELETE", flows, headers=actor, json={"ids": [item["id"] for item in created]}))


# ------------------------------------------------ direct read-only SQL access
def test_planner_statistics_do_not_reveal_other_advisors_values(admin, direct):
    def estimates():
        """Planner's row estimates seen by Alice's read-only login for a frequent and an absent surname."""
        conn, result = direct("bi_one"), []
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.clients WHERE last_name = 'Frequent'")
            assert cur.fetchone()[0] == 0                        # she cannot read the rows
            for name in ("Frequent", "Nobody at all"):
                cur.execute("EXPLAIN (FORMAT JSON) SELECT * FROM public.clients WHERE last_name = %s", (name,))
                result.append(cur.fetchone()[0][0]["Plan"]["Plan Rows"])
        conn.rollback()                                          # release the lock before ALTER TABLE
        return result

    # BI sees no row of clients at all (api_only in upgrade.sql). The rule only
    # scales the planner's estimate down by a constant, the ratio still gives
    # the frequency away; enough rows make the leak visible above rounding.
    with admin.cursor() as cur:
        cur.execute("""INSERT INTO clients(advisor_id, first_name, last_name, birth_date)
                       SELECT 2, 'Stat', CASE WHEN g % 2 = 0 THEN 'Frequent' ELSE 'Name' || g END, '1980-01-01'
                       FROM generate_series(1, 20000) g""")
        try:
            cur.execute("ANALYZE clients")
            cur.execute("""SELECT attname FROM pg_stats WHERE schemaname = 'public' AND tablename = 'clients'
                           ORDER BY 1""")
            # Only key columns keep statistics; no personal column does.
            assert [row[0] for row in cur.fetchall()] == ["advisor_id", "id"]
            frequent, absent = estimates()
            assert frequent == absent

            # Statistics collected before the change are thrown away by upgrade.sql.
            cur.execute("ALTER TABLE clients ALTER COLUMN last_name SET STATISTICS -1")
            cur.execute("ANALYZE clients")
            frequent, absent = estimates()
            assert frequent > 10 * absent                        # the leak
            cur.execute((ROOT / "sql/upgrade.sql").read_text(encoding="utf-8-sig"))
            cur.execute("ANALYZE clients")
            cur.execute("SELECT count(*) FROM pg_stats WHERE tablename = 'clients' AND attname = 'last_name'")
            assert cur.fetchone()[0] == 0
            frequent, absent = estimates()
            assert frequent == absent
        finally:
            cur.execute("DELETE FROM clients WHERE advisor_id = 2 AND first_name = 'Stat'")
    with admin.cursor() as cur:
        # No data column of any advisor table collects statistics; shared dictionaries may.
        cur.execute("""SELECT c.relname || '.' || a.attname FROM pg_class c
                       JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                       WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
                         AND c.relname IN ('clients', 'accounts', 'assets', 'liabilities', 'account_products',
                                           'account_product_flows', 'account_product_valuations',
                                           'asset_valuations', 'liability_balances', 'client_reports',
                                           'rpt_portfolio_summary', 'rpt_client_net_worth', 'user_credentials')
                         AND a.attname IN ('first_name', 'last_name', 'email', 'phone', 'birth_date', 'note',
                                           'account_number', 'title', 'value', 'balance', 'principal_amount',
                                           'purchase_value', 'end_value', 'net_worth', 'client_name',
                                           'password_hash', 'totp_enabled_at')
                         AND a.attstattarget IS DISTINCT FROM 0""")
        assert cur.fetchall() == []


# --------------------------------------------------------------- deployment
def test_api_documentation_is_off_unless_enabled():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from app.main import app; "
            "print(app.docs_url, app.redoc_url, app.openapi_url)")
    environment = {k: v for k, v in os.environ.items() if k != "API_DOCS"}
    for value, expected in ((None, "None None None"), ("false", "None None None"),
                            ("true", "/docs /redoc /openapi.json")):
        env = {**environment, **({"API_DOCS": value} if value else {})}
        run = subprocess.run([sys.executable, "-c", code, str(ROOT)], env=env, capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        assert run.stdout.strip() == expected


def test_compose_does_not_hand_owner_secrets_to_the_api():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    api = compose[compose.index("  api:"):compose.index("  worker:")]
    worker = compose[compose.index("  worker:"):]
    # The worker is the only service with the owner connection and is not published.
    assert ".env.owner" in worker and "ports:" not in worker.split("volumes:")[0]
    assert "env_file" not in api
    for secret in ("OWNER_DATABASE_URL", "POSTGRES_PASSWORD:", "POSTGRES_USER:"):
        assert secret not in "\n".join(line for line in api.splitlines() if not line.strip().startswith("#"))
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert not any(line.startswith("OWNER_DATABASE_URL") for line in example.splitlines())
    assert (ROOT / ".env.owner.example").read_text(encoding="utf-8").count("OWNER_DATABASE_URL=") == 1
    for ignore in (".gitignore", ".dockerignore"):
        assert ".env.owner" in (ROOT / ignore).read_text(encoding="utf-8").split()
