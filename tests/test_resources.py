from decimal import Decimal

import pytest


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("path", [
    "/clients/1/assets", "/clients/1/liabilities", "/institutions/", "/regions/", "/currencies/",
    "/clients/1/account-products", "/assets/1/owners", "/liabilities/1/balances",
    "/products/1/region-weights", "/currencies/CZK/exchange-rates",
])
def test_new_resources_require_authentication(api, path):
    checked(api.get(path), 401)


@pytest.mark.parametrize("path", [
    "/assets/2", "/liabilities/2", "/institutions/3", "/assets/2/owners",
    "/liabilities/2/owners", "/liabilities/2/balances", "/liabilities/1/balances/2",
    "/clients/2/assets", "/clients/2/liabilities", "/clients/2/account-products",
    "/products/3/subclass-weights", "/products/3/region-weights", "/products/3/currency-weights",
    "/account-products/2", "/account-products/2/flows", "/account-products/2/valuations",
])
def test_new_resources_reject_foreign_parents(api, headers, path):
    checked(api.get(path, headers=headers(1)), 404)


@pytest.mark.parametrize("resource,payload", [
    ("assets", {"title": "House", "currency_code": "CZK", "asset_subclass_id": 1, "purchase_value": "2500000.12"}),
    ("liabilities", {"title": "Mortgage", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "2000000.12"}),
])
def test_private_resources_and_ownership(api, headers, resource, payload):
    auth = headers(1)
    checked(api.post(f"/clients/1/{resource}", headers=auth, json={**payload, "advisor_id": 2}), 422)
    obj = checked(api.post(f"/clients/1/{resource}", headers=auth, json=payload))
    path = f"/{resource}/{obj['id']}"
    assert obj["advisor_id"] == 1
    assert {r["advisor_id"] for r in checked(api.get(f"/clients/1/{resource}", headers=auth))} == {1}
    for other in (2, 3):
        checked(api.get(path, headers=headers(other)), 404)
        checked(api.patch(path, headers=headers(other), json={"note": "attack"}), 404)
        checked(api.delete(path, headers=headers(other)), 404)
    checked(api.patch(path, headers=auth, json={"title": None}), 422)
    checked(api.patch(path, headers=auth, json={"advisor_id": 2}), 422)
    checked(api.patch(path, headers=auth, json={"note": "Edited"}))
    checked(api.put(path + "/owners/2", headers=auth, json={"ownership_share": "1"}), 404)
    for invalid in ("0", "1.01"):
        checked(api.put(path + "/owners/1", headers=auth, json={"ownership_share": invalid}), 422)
    checked(api.put(path + "/owners/1", headers=auth, json={"ownership_share": "0.75"}))
    assert checked(api.get(path + "/owners", headers=auth))[0]["ownership_share"] == "0.75"
    assert obj["id"] in {r["id"] for r in checked(api.get(f"/clients/1/{resource}", headers=auth))}
    checked(api.delete(path + "/owners/1", headers=auth), 409)
    checked(api.delete(path, headers=auth))
    assert obj["id"] not in {r["id"] for r in checked(api.get(f"/clients/1/{resource}", headers=auth))}


def test_liability_references_and_balances(api, headers):
    auth = headers(1)
    payload = {"title": "Mortgage", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "100"}
    for foreign in ({"collateral_asset_id": 2}, {"institution_id": 3}):
        checked(api.post("/clients/1/liabilities", headers=auth, json={**payload, **foreign}), 404)
        checked(api.patch("/liabilities/1", headers=auth, json=foreign), 404)
    obj = checked(api.post("/clients/1/liabilities", headers=auth, json={**payload, "collateral_asset_id": 1, "institution_id": 1}))
    path = f"/liabilities/{obj['id']}"
    balance = {"balance_date": "2026-11-01", "balance": "99.1234567890123456789"}
    row = checked(api.post(path + "/balances", headers=auth, json=balance))
    assert row["balance"] == balance["balance"]
    checked(api.post(path + "/balances", headers=auth, json=balance), 409)
    balance_path = path + f"/balances/{row['id']}"
    checked(api.patch(balance_path, headers=auth, json={"liability_id": 2}), 422)
    checked(api.patch(balance_path, headers=auth, json={"balance": "-1"}), 422)
    checked(api.patch(balance_path, headers=auth, json={"balance": "90", "source": "edited"}))
    assert Decimal(checked(api.get(balance_path, headers=auth))["balance"]) == 90
    checked(api.delete(balance_path, headers=auth))
    checked(api.delete(path, headers=auth))


def test_institutions_shared_permissions_and_private_links(api, headers):
    auth, service_admin = headers(1), headers(3)
    for method in ("patch", "delete"):
        kwargs = {"json": {"name": "Attack"}} if method == "patch" else {}
        checked(getattr(api, method)("/institutions/1", headers=auth, **kwargs), 403)
    checked(api.post("/institutions/?shared=true", headers=auth, json={"name": "Attack"}), 403)
    for shared, actor in ((False, auth), (True, service_admin)):
        row = checked(api.post(f"/institutions/?shared={str(shared).lower()}", headers=actor,
                               json={"name": "New institution", "country_code": "CZ"}))
        path = f"/institutions/{row['id']}"
        assert row["advisor_id"] == (None if shared else 1)
        checked(api.patch(path, headers=actor, json={"institution_type": "bank"}))
        checked(api.get(path, headers=headers(2)), 200 if shared else 404)
        checked(api.patch(path, headers=actor, json={"advisor_id": None}), 422)
        checked(api.delete(path, headers=actor))


@pytest.mark.parametrize("resource,payload", [
    ("account-types", {"name": "New type", "is_tax_advantaged": True}),
    ("product-classes", {"name": "New class", "code": "new-test"}),
    ("product-subclasses", {"name": "New subclass", "code": "new-test", "product_class_id": 1}),
    ("regions", {"name": "New region", "code": "new-test"}),
    ("asset-classes", {"name": "New class", "code": "new-test"}),
    ("asset-subclasses", {"name": "New subclass", "code": "new-test", "asset_class_id": 1}),
    ("liability-types", {"name": "New type", "code": "new-test"}),
    ("flow-types", {"name": "New type", "code": "new-test", "direction": "none"}),
])
def test_dictionary_admin_writes(api, headers, resource, payload):
    reader, writer = headers(1), headers(3)
    checked(api.get(f"/{resource}/", headers=reader))
    checked(api.post(f"/{resource}/", headers=reader, json=payload), 403)
    row = checked(api.post(f"/{resource}/", headers=writer, json=payload))
    path = f"/{resource}/{row['id']}"
    checked(api.patch(path, headers=reader, json={"name": "Attack"}), 403)
    checked(api.delete(path, headers=reader), 403)
    checked(api.patch(path, headers=writer, json={"name": None}), 422)
    checked(api.patch(path, headers=writer, json={"name": "Updated"}))
    assert checked(api.get(path, headers=reader))["name"] == "Updated"
    checked(api.delete(path, headers=writer))


@pytest.mark.parametrize("kind,component", [("subclass", "1"), ("region", "1"), ("currency", "CZK")])
def test_product_weight_ownership(api, headers, kind, component):
    writer, service_admin = headers(1), headers(3)
    suffix = f"/{kind}-weights/{component}/2026-11-01"
    for product_id, expected in ((1, 403), (3, 404)):
        path = f"/products/{product_id}" + suffix
        checked(api.put(path, headers=writer, json={"weight": "0.6"}), expected)
        checked(api.delete(path, headers=writer), expected)
    for product_id, actor in ((1, service_admin), (2, writer)):
        path = f"/products/{product_id}" + suffix
        checked(api.put(path, headers=actor, json={"weight": "1.1"}), 422)
        checked(api.put(path, headers=actor, json={"weight": "0.6"}))
        updated = checked(api.put(path, headers=actor, json={"weight": "0.4"}))
        assert Decimal(updated["weight"]) == Decimal("0.4")
        rows = checked(api.get(f"/products/{product_id}/{kind}-weights", headers=writer))
        assert len([r for r in rows if r["as_of_date"] == "2026-11-01"]) == 1
        checked(api.delete(path, headers=actor))


def test_currencies_and_exchange_rates_admin_only(api, headers):
    reader, writer = headers(1), headers(3)
    checked(api.post("/currencies/", headers=reader, json={"code": "USD", "name": "Dollar"}), 403)
    checked(api.post("/currencies/", headers=writer, json={"code": "USD", "name": "Dollar"}))
    checked(api.patch("/currencies/USD", headers=reader, json={"name": "Attack"}), 403)
    checked(api.patch("/currencies/USD", headers=writer, json={"minor_unit": 2}))
    path = "/currencies/USD/exchange-rates/2026-11-01"
    checked(api.put(path, headers=reader, json={"rate": "25"}), 403)
    checked(api.put(path, headers=writer, json={"rate": "0"}), 422)
    checked(api.put(path, headers=writer, json={"rate": "25.123456789", "source": "test"}))
    checked(api.put(path, headers=writer, json={"rate": "24.123456789"}))
    rows = checked(api.get("/currencies/USD/exchange-rates", headers=reader))
    assert len(rows) == 1 and rows[0]["rate"] == "24.123456789"
    checked(api.delete(path, headers=reader), 403)
    checked(api.delete("/currencies/USD", headers=writer), 409)  # Referenced by the rate.
    checked(api.delete(path, headers=writer))
    checked(api.delete("/currencies/USD", headers=reader), 403)
    checked(api.delete("/currencies/USD", headers=writer))


def test_holdings_follow_accounts_and_all_coowners(api, headers):
    auth = headers(1)
    account = checked(api.post("/clients/1/accounts", headers=auth, json={"account_number": "new-holding-test", "currency_code": "CZK"}))
    path = f"/accounts/{account['id']}"
    holding = checked(api.post(path + "/account-products", headers=auth, json={"product_id": 1, "currency_code": "CZK"}))
    assert holding["account_id"] == account["id"]
    holding_path = f"/account-products/{holding['id']}"
    for suffix in ("", "/flows", "/valuations"):
        checked(api.get(holding_path + suffix, headers=auth))
        checked(api.get(holding_path + suffix, headers=headers(2)), 404)
    coowner = checked(api.post("/clients/", headers=auth, json={"first_name": "Co", "last_name": "Owner"}))
    for client_id in (1, coowner["id"]):
        checked(api.put(path + f"/owners/{client_id}", headers=auth, json={"ownership_share": "0.5"}))
        rows = checked(api.get(f"/clients/{client_id}/account-products", headers=auth))
        assert holding["id"] in {r["id"] for r in rows}
    checked(api.delete(path + "/owners/1", headers=auth))
    checked(api.get(holding_path, headers=auth))
    checked(api.delete(holding_path, headers=auth))
    checked(api.delete(path + f"/owners/{coowner['id']}", headers=auth), 409)
    checked(api.delete(path, headers=auth))
    checked(api.delete(f"/clients/{coowner['id']}", headers=auth))


def test_openapi_uses_current_schema_names(api):
    document = checked(api.get("/openapi.json"))
    assert "/account-products/{account_product_id}/valuations" in document["paths"]
    assert "/account-products/{account_product_id}/flows" in document["paths"]
    assert "/accounts/{account_id}/account-products" in document["paths"]
    assert not any(p.startswith("/accounts/") and "/products" in p for p in document["paths"])
    for resource in ("accounts", "assets", "liabilities"):
        assert f"/{resource}/" not in document["paths"]
        assert {"post", "get"} <= document["paths"][f"/clients/{{client_id}}/{resource}"].keys()
    assert not any("client-products" in p or "statuses" in p or "/metadata" in p for p in document["paths"])
    assert not any(n.startswith(("ClientProduct", "CpFlow", "CpStatus")) for n in document["components"]["schemas"])
    create = document["components"]["schemas"]["AccountProductCreate"]
    assert "account_id" not in create["properties"]
    assert "account_id" in document["components"]["schemas"]["AccountProductResponse"]["properties"]
