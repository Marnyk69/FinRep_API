from decimal import Decimal

import pytest


def test_login(api):
    for email, password, expected in [
        ("alice@test.local", "test-password", 200),
        ("alice@test.local", "wrong", 401),
        ("inactive@test.local", "test-password", 401),
        ("unknown@test.local", "test-password", 401),
    ]:
        result = api.post("/auth/login", data={"username": email, "password": password})
        assert result.status_code == expected, result.text
        if expected == 200:
            token = result.json()["access_token"]
            assert api.get("/clients/", headers={"Authorization": "Bearer " + token}).status_code == 200


@pytest.mark.parametrize("token", ["not-a-token", "0", "a" * 43, "a.b.c", "x" * 1000])
def test_invalid_tokens(api, token):
    assert api.get("/clients/", headers={"Authorization": "Bearer " + token}).status_code == 401


@pytest.mark.parametrize("path", [
    "/clients/", "/products/", "/clients/1/accounts", "/buckets/", "/currencies/",
    "/accounts/1/account-products", "/clients/1/reports/portfolio",
])
def test_auth_required(api, path):
    assert api.get(path).status_code == 401


@pytest.mark.parametrize("path", [
    "/clients/2", "/accounts/2", "/products/3", "/clients/2/accounts",
    "/accounts/2/account-products", "/account-products/2",
    "/account-products/2/flows", "/account-products/2/valuations",
    "/clients/2/reports/portfolio", "/clients/2/reports/portfolio/graph", "/accounts/2/owners",
])
def test_foreign_ids_not_found(api, headers, path):
    assert api.get(path, headers=headers(1)).status_code == 404


def test_shared_and_private_catalogs(api, headers):
    assert {r["id"] for r in api.get("/products/", headers=headers(1)).json()} == {1, 2}
    assert {r["id"] for r in api.get("/institutions/", headers=headers(1)).json()} == {1, 2}
    assert api.patch("/products/1", headers=headers(1), json={"title": "Attack"}).status_code == 403
    assert api.post("/products/?shared=true", headers=headers(1), json={
        "title": "Attack", "product_class_id": 1, "currency_code": "CZK"
    }).status_code == 403
    assert api.post("/buckets/?shared=true", headers=headers(1), json={"name": "Attack"}).status_code == 403
    assert api.get("/flow-types/", headers=headers(1)).status_code == 200


def test_payload_cannot_set_identity(api, headers):
    assert api.post("/clients/", headers=headers(1), json={
        "first_name": "Attack", "last_name": "Test", "advisor_id": 2
    }).status_code == 422
    assert api.patch("/clients/1", headers=headers(1), json={"advisor_id": 2}).status_code == 422
    assert api.patch("/clients/1", headers=headers(1), json={"first_name": None}).status_code == 422


def test_foreign_relationships(api, headers):
    auth = headers(1)
    assert api.put("/accounts/1/owners/2", headers=auth, json={"ownership_share": "1"}).status_code == 404
    assert api.patch("/account-products/1", headers=auth, json={"account_id": 2}).status_code == 422
    for patch in ({"product_id": 3}, {"bucket_id": 3}):
        assert api.patch("/account-products/1", headers=auth, json=patch).status_code == 404
    assert api.patch("/accounts/1", headers=auth, json={"institution_id": 3}).status_code == 404
    assert api.get("/account-products/1", headers=auth).json()["product_id"] == 2


def test_report_reads_database_without_recalculation(api, headers):
    response = api.get("/clients/1/reports/portfolio", headers=headers(1))
    assert response.status_code == 200, response.text
    assert len(response.json()) == 1
    assert Decimal(response.json()[0]["xirr"]) == Decimal("0.1234567891")
    euro = api.get("/clients/1/reports/portfolio?currency=EUR", headers=headers(1)).json()
    assert Decimal(euro[0]["end_value"]) == Decimal("4.4")
    assert api.get("/clients/1/reports/portfolio/graph", headers=headers(1)).status_code == 200


def test_crud_and_atomic_bulk_changes(api, headers):
    auth = headers(1)
    def post(path, body):
        result = api.post(path, headers=auth, json=body)
        assert result.status_code == 200, result.text
        return result.json()
    client = post("/clients/", {"first_name": "New", "last_name": "Client", "birth_date": "1990-01-01"})
    account = post(f"/clients/{client['id']}/accounts", {"account_number": "CRUD-test", "currency_code": "CZK"})
    ownership_path = f"/accounts/{account['id']}/owners/{client['id']}"
    assert api.put(ownership_path, headers=auth, json={"ownership_share": "0.5"}).status_code == 200
    bucket = post("/buckets/", {"name": "CRUD bucket"})
    product = post("/products/", {
        "title": "New product", "product_class_id": 1, "currency_code": "CZK",
        "management_fee": "0.01234567890123456789",
    })
    assert product["management_fee"] == "0.01234567890123456789"
    path = f"/accounts/{account['id']}/account-products"
    holding = post(path, {"product_id": product["id"],
                          "currency_code": "CZK", "bucket_id": bucket["id"]})
    path = f"/account-products/{holding['id']}"
    flow = post(path + "/flows", [{"currency_code": "CZK", "flow_type_id": 1,
                                  "flow_date": "2026-01-01", "value": "123.456789"}])[0]
    status = post(path + "/valuations", [{"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "140"}])[0]
    response = api.patch(path + "/flows", headers=auth, json=[
        {"id": flow["id"], "value": "999"}, {"id": 2, "value": "1"},
    ])
    assert response.status_code == 404
    assert Decimal(api.get(path + "/flows", headers=auth).json()[0]["value"]) == Decimal("123.456789")
    assert api.patch(path + "/flows", headers=auth, json=[{"id": flow["id"], "source": "edited"}]).status_code == 200
    assert api.patch(path + f"/valuations/{status['id']}", headers=auth, json={"value": "150"}).status_code == 200
    # A duplicate valuation must roll back the entire bulk insert.
    response = api.post(path + "/valuations", headers=auth, json=[
        {"currency_code": "CZK", "valuation_date": "2026-09-29", "value": "1"},
        {"currency_code": "CZK", "valuation_date": "2026-09-30", "value": "2"},
    ])
    assert response.status_code == 409
    assert len(api.get(path + "/valuations", headers=auth).json()) == 1
    for suffix, item in (("flows", flow), ("valuations", status)):
        response = api.request("DELETE", path + "/" + suffix, headers=auth, json={"ids": [item["id"], 2]})
        assert response.json() == {"deleted": 1}
    for endpoint in (path, f"/accounts/{account['id']}", f"/clients/{client['id']}",
                     f"/products/{product['id']}", f"/buckets/{bucket['id']}"):
        assert api.delete(endpoint, headers=auth).status_code == 200

