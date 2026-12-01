from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest


RESOURCES = [
    ("accounts", "account_id", {"account_number": "client-resource-test", "currency_code": "CZK"}),
    ("assets", "asset_id", {"title": "Client house", "currency_code": "CZK", "asset_subclass_id": 1, "purchase_value": "100"}),
    ("liabilities", "liability_id", {"title": "Client loan", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "100"}),
]


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("resource,key,payload", RESOURCES)
def test_create_and_list_only_for_owned_client(api, headers, resource, key, payload):
    auth = headers(1)
    checked(api.post(f"/clients/1/{resource}", json=payload), 401)
    for client_id in (2, 999999):
        checked(api.post(f"/clients/{client_id}/{resource}", headers=auth, json=payload), 404)
        checked(api.get(f"/clients/{client_id}/{resource}", headers=auth), 404)
    # A service admin also has no access to another advisor's client.
    checked(api.post(f"/clients/1/{resource}", headers=headers(3), json=payload), 404)
    for field in ("client_id", "advisor_id"):
        checked(api.post(f"/clients/1/{resource}", headers=auth, json={**payload, field: 2}), 422)
    for suffix in ("", "/"):
        checked(api.post(f"/{resource}{suffix}", headers=auth, json=payload), 404)
        checked(api.get(f"/{resource}{suffix}", headers=auth), 404)

    other_client = checked(api.post("/clients/", headers=auth, json={"first_name": "Other", "last_name": "Client"}))
    obj = checked(api.post(f"/clients/1/{resource}", headers=auth, json=payload))
    path = f"/{resource}/{obj['id']}"
    owners = checked(api.get(path + "/owners", headers=auth))
    assert len(owners) == 1 and owners[0]["client_id"] == 1
    assert owners[0][key] == obj["id"] and Decimal(owners[0]["ownership_share"]) == 1
    assert obj["id"] in {row["id"] for row in checked(api.get(f"/clients/1/{resource}", headers=auth))}
    assert checked(api.get(f"/clients/{other_client['id']}/{resource}", headers=auth)) == []
    checked(api.delete(path + "/owners/1", headers=auth), 409)
    checked(api.put(path + "/owners/2", headers=auth, json={"ownership_share": "1"}), 404)
    # Transfer to another client of the same advisor without leaving an orphan.
    # Shares may never exceed 100 %, so a second full owner is refused ...
    checked(api.put(path + f"/owners/{other_client['id']}", headers=auth, json={"ownership_share": "1"}), 409)
    # ... and the transfer is done by replacing the whole list at once.
    owners = checked(api.put(path + "/owners", headers=auth,
                             json=[{"client_id": other_client["id"], "ownership_share": "1"}]))
    assert [row["client_id"] for row in owners] == [other_client["id"]]
    assert obj["id"] not in {row["id"] for row in checked(api.get(f"/clients/1/{resource}", headers=auth))}
    assert {row["id"] for row in checked(api.get(f"/clients/{other_client['id']}/{resource}", headers=auth))} == {obj["id"]}
    checked(api.delete(path + f"/owners/{other_client['id']}", headers=auth), 409)
    checked(api.delete(path, headers=auth))
    checked(api.delete(f"/clients/{other_client['id']}", headers=auth))


@pytest.mark.parametrize("resource,key,payload", RESOURCES)
def test_failed_ownership_insert_rolls_back_resource(api, headers, admin, resource, key, payload):
    auth = headers(1)
    ownership = key.removesuffix("_id") + "_ownership"
    # Simulate a database rejection after the resource INSERT has succeeded.
    with admin.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM public.{resource}")
        before = cur.fetchone()[0]
        cur.execute(f"CREATE POLICY test_reject_owner ON public.{ownership} AS RESTRICTIVE FOR INSERT WITH CHECK (false)")
        try:
            checked(api.post(f"/clients/1/{resource}", headers=auth, json=payload), 403)
            cur.execute(f"SELECT count(*) FROM public.{resource}")
            assert cur.fetchone()[0] == before
        finally:
            cur.execute(f"DROP POLICY test_reject_owner ON public.{ownership}")


@pytest.mark.parametrize("resource,key,payload", RESOURCES)
def test_concurrent_owner_removal_preserves_one_owner(api, headers, resource, key, payload):
    auth = headers(1)
    other_client = checked(api.post("/clients/", headers=auth, json={"first_name": "Co", "last_name": "Owner"}))
    obj = checked(api.post(f"/clients/1/{resource}", headers=auth, json=payload))
    path = f"/{resource}/{obj['id']}"
    for client_id in (1, other_client["id"]):
        checked(api.put(path + f"/owners/{client_id}", headers=auth, json={"ownership_share": "0.5"}))
    barrier = Barrier(2)

    def remove(client_id):
        barrier.wait(timeout=10)
        return api.delete(path + f"/owners/{client_id}", headers=auth)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(remove, client_id) for client_id in (1, other_client["id"])]
        responses = [future.result(timeout=15) for future in futures]
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert len(checked(api.get(path + "/owners", headers=auth))) == 1
    checked(api.delete(path, headers=auth))
    checked(api.delete(f"/clients/{other_client['id']}", headers=auth))


@pytest.mark.parametrize("advisor", [1, 3])
def test_short_holding_routes_check_advisor(api, headers, advisor):
    auth = headers(advisor)
    checked(api.post("/accounts/2/account-products", headers=auth,
                     json={"product_id": 1, "currency_code": "CZK"}), 404)
    checked(api.patch("/account-products/2", headers=auth, json={"note": "Attack"}), 404)
    checked(api.delete("/account-products/2", headers=auth), 404)
    for suffix, payload in (
        ("flows", {"flow_date": "2026-11-01", "flow_type_id": 1}),
        ("valuations", {"valuation_date": "2026-11-01"}),
    ):
        path = f"/account-products/2/{suffix}"
        checked(api.get(path + "/2", headers=auth), 404)
        checked(api.post(path, headers=auth, json=[{**payload, "currency_code": "CZK", "value": "1"}]), 404)
        checked(api.request("DELETE", path, headers=auth, json={"ids": [2]}), 404)
    checked(api.patch("/account-products/2/flows", headers=auth, json=[{"id": 2, "value": "1"}]), 404)
    checked(api.patch("/account-products/2/valuations/2", headers=auth, json={"value": "1"}), 404)


def test_short_routes_still_check_holding_of_child_record(api, headers):
    auth = headers(1)
    for suffix in ("flows", "valuations"):
        path = f"/account-products/1/{suffix}"
        checked(api.get(path + "/2", headers=auth), 404)
        assert checked(api.request("DELETE", path, headers=auth, json={"ids": [2]})) == {"deleted": 0}
    checked(api.patch("/account-products/1/flows", headers=auth, json=[{"id": 2, "value": "1"}]), 404)
    checked(api.patch("/account-products/1/valuations/2", headers=auth, json={"value": "1"}), 404)
