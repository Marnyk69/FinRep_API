from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg2
import pytest


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def graph(api, headers, admin):
    auth = headers(1)

    def post(path, payload):
        return checked(api.post(path, headers=auth, json=payload))

    clients = [post("/clients/", {"first_name": "Cascade", "last_name": label})["id"]
               for label in ("Main", "Coowner")]
    result = {"client": clients[0], "coowner": clients[1], "auth": auth}
    try:
        for label in ("sole", "shared"):
            group = {}
            result[label] = group
            group["asset"] = post(f"/clients/{clients[0]}/assets", {
                "title": label, "currency_code": "CZK", "purchase_value": "100", "asset_subclass_id": 1,
            })["id"]
            group["account"] = post(f"/clients/{clients[0]}/accounts", {
                "account_number": f"cascade-{clients[0]}-{label}", "currency_code": "CZK",
            })["id"]
            group["liability"] = post(f"/clients/{clients[0]}/liabilities", {
                "title": label, "currency_code": "CZK", "principal_amount": "50", "liability_type_id": 1,
                "collateral_asset_id": group["asset"],
            })["id"]
            owners = clients if label == "shared" else clients[:1]
            if label == "shared":
                for resource in ("account", "asset", "liability"):
                    plural = "liabilities" if resource == "liability" else resource + "s"
                    for client_id in owners:
                        checked(api.put(f"/{plural}/{group[resource]}/owners/{client_id}", headers=auth,
                                        json={"ownership_share": "0.5"}))
            group["holding"] = post(f"/accounts/{group['account']}/account-products", {
                "product_id": 1, "bucket_id": 1, "currency_code": "CZK",
            })["id"]
            group["flow"] = post(f"/account-products/{group['holding']}/flows", [{
                "currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-01-01", "value": "100",
            }])[0]["id"]
            group["valuation"] = post(f"/account-products/{group['holding']}/valuations", [{
                "currency_code": "CZK", "valuation_date": "2026-10-01", "value": "110",
            }])[0]["id"]
            group["asset_valuation"] = post(f"/assets/{group['asset']}/valuations", [{
                "currency_code": "CZK", "valuation_date": "2026-10-01", "value": "110",
            }])[0]["id"]
            group["balance"] = post(f"/liabilities/{group['liability']}/balances", {
                "balance_date": "2026-10-01", "balance": "45",
            })["id"]
            with admin.cursor() as cur:
                cur.execute("""INSERT INTO account_product_metrics
                    (account_product_id, advisor_id, as_of_date, currency_code, end_value)
                    VALUES (%s,1,'2026-10-01','CZK',110)""", (group["holding"],))
                for client_id in owners:
                    cur.execute("""INSERT INTO rpt_portfolio_products
                        (advisor_id,client_id,account_id,account_product_id,product_id,currency_code,as_of_date)
                        VALUES (1,%s,%s,%s,1,'CZK','2026-10-01')""",
                                (client_id, group["account"], group["holding"]))
                    cur.execute("""INSERT INTO rpt_product_timeseries
                        (advisor_id,client_id,account_product_id,currency_code,value_date)
                        VALUES (1,%s,%s,'CZK','2026-10-01')""", (client_id, group["holding"]))
        with admin.cursor() as cur:
            for client_id in clients:
                cur.execute("""INSERT INTO rpt_portfolio_summary(advisor_id,client_id,currency_code,as_of_date)
                    VALUES (1,%s,'CZK','2026-10-01')""", (client_id,))
                cur.execute("""INSERT INTO rpt_portfolio_timeseries(advisor_id,client_id,currency_code,value_date)
                    VALUES (1,%s,'CZK','2026-10-01')""", (client_id,))
        yield result
    finally:
        with admin.cursor() as cur:
            for client_id in clients:
                cur.execute("SELECT public.delete_client(id) FROM public.clients WHERE id=%s", (client_id,))


TABLES = {
    "account": "accounts", "asset": "assets", "liability": "liabilities",
    "holding": "account_products", "flow": "account_product_flows",
    "valuation": "account_product_valuations", "asset_valuation": "asset_valuations",
    "balance": "liability_balances",
}


def assert_group(admin, group, present):
    with admin.cursor() as cur:
        for key, table in TABLES.items():
            cur.execute(f"SELECT count(*) FROM public.{table} WHERE id=%s", (group[key],))
            assert cur.fetchone()[0] == int(present), table
        cur.execute("SELECT count(*) FROM account_product_metrics WHERE account_product_id=%s", (group["holding"],))
        assert cur.fetchone()[0] == int(present)


@pytest.mark.parametrize("via", ["api", "sql"])
def test_client_delete_preserves_coowned_resources(api, headers, admin, direct, graph, via):
    path = f"/clients/{graph['client']}"
    for actor in (2, 3):
        checked(api.delete(path, headers=headers(actor)), 404)
    assert_group(admin, graph["sole"], True)
    if via == "api":
        checked(api.delete(path, headers=graph["auth"]))
    else:
        connection = direct()
        with connection.cursor() as cur:
            cur.execute("SELECT public.delete_client(%s)", (graph["client"],))
        connection.commit()
    checked(api.delete(path, headers=graph["auth"]), 404)
    assert_group(admin, graph["sole"], False)
    assert_group(admin, graph["shared"], True)
    with admin.cursor() as cur:
        for resource in ("account", "asset", "liability"):
            cur.execute(f"SELECT client_id,ownership_share FROM {resource}_ownership WHERE {resource}_id=%s",
                        (graph["shared"][resource],))
            assert cur.fetchall() == [(graph["coowner"], 0.5)]
        for table in ("rpt_portfolio_products", "rpt_product_timeseries", "rpt_portfolio_summary", "rpt_portfolio_timeseries"):
            cur.execute(f"SELECT client_id FROM {table} WHERE client_id IN (%s,%s)",
                        (graph["client"], graph["coowner"]))
            assert cur.fetchall() == [(graph["coowner"],)], table
    checked(api.delete(f"/clients/{graph['coowner']}", headers=graph["auth"]))
    assert_group(admin, graph["shared"], False)
    checked(api.get("/products/1", headers=graph["auth"]))
    checked(api.get("/institutions/1", headers=graph["auth"]))


@pytest.mark.parametrize("resource", ["account", "holding", "asset", "liability"])
def test_parent_delete_uses_database_cascades(api, admin, graph, resource):
    group = graph["shared"]
    path = {"account": "accounts", "holding": "account-products", "asset": "assets", "liability": "liabilities"}[resource]
    checked(api.delete(f"/{path}/{group[resource]}", headers=graph["auth"]))
    removed = {
        "account": ("account", "holding", "flow", "valuation"),
        "holding": ("holding", "flow", "valuation"),
        "asset": ("asset", "asset_valuation"),
        "liability": ("liability", "balance"),
    }[resource]
    with admin.cursor() as cur:
        for key, table in TABLES.items():
            cur.execute(f"SELECT count(*) FROM {table} WHERE id=%s", (group[key],))
            assert cur.fetchone()[0] == int(key not in removed), table
        if resource in ("account", "holding"):
            for table in ("account_product_metrics", "rpt_portfolio_products", "rpt_product_timeseries"):
                cur.execute(f"SELECT count(*) FROM {table} WHERE account_product_id=%s", (group["holding"],))
                assert cur.fetchone()[0] == 0
        else:
            cur.execute(f"SELECT count(*) FROM {resource}_ownership WHERE {resource}_id=%s", (group[resource],))
            assert cur.fetchone()[0] == 0
        if resource == "asset":
            cur.execute("SELECT collateral_asset_id FROM liabilities WHERE id=%s", (group["liability"],))
            assert cur.fetchone()[0] is None


def test_client_delete_rolls_back_every_cascade_on_failure(api, admin, graph):
    with admin.cursor() as cur:
        cur.execute("""CREATE FUNCTION public.test_reject_client_delete() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'Test rollback' USING ERRCODE='23514'; END $$;
            CREATE TRIGGER test_reject_client_delete BEFORE DELETE ON public.clients
            FOR EACH ROW EXECUTE FUNCTION public.test_reject_client_delete();""")
        try:
            checked(api.delete(f"/clients/{graph['client']}", headers=graph["auth"]), 422)
            assert_group(admin, graph["sole"], True)
            assert_group(admin, graph["shared"], True)
            for table, expected in (("rpt_portfolio_products", 3), ("rpt_product_timeseries", 3),
                                    ("rpt_portfolio_summary", 2), ("rpt_portfolio_timeseries", 2)):
                cur.execute(f"SELECT count(*) FROM {table} WHERE client_id IN (%s,%s)",
                            (graph["client"], graph["coowner"]))
                assert cur.fetchone()[0] == expected, table
        finally:
            cur.execute("DROP TRIGGER test_reject_client_delete ON public.clients")
            cur.execute("DROP FUNCTION public.test_reject_client_delete()")


def test_concurrent_deletion_of_coowners_does_not_leave_orphans(api, admin, graph):
    barrier = Barrier(2)

    def remove(client_id):
        barrier.wait(timeout=10)
        return api.delete(f"/clients/{client_id}", headers=graph["auth"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(remove, graph[key]) for key in ("client", "coowner")]
        responses = [future.result(timeout=20) for future in futures]
    for response in responses:
        checked(response)
    assert_group(admin, graph["sole"], False)
    assert_group(admin, graph["shared"], False)


def test_delete_client_function_honors_rls_and_readonly_profile(direct):
    with pytest.raises(psycopg2.errors.NoDataFound):
        with direct().cursor() as cur:
            cur.execute("SELECT public.delete_client(2)")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct("bi_one").cursor() as cur:
            cur.execute("SELECT public.delete_client(1)")
