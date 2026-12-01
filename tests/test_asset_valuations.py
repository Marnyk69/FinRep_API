import psycopg2
import pytest


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_asset_valuations_crud_atomicity_and_cascade(api, headers, admin):
    auth = headers(1)
    asset = checked(api.post("/clients/1/assets", headers=auth, json={
        "title": "Valued house", "currency_code": "CZK", "asset_subclass_id": 1,
        "purchase_value": "1000000",
    }))
    path = f"/assets/{asset['id']}/valuations"
    assert checked(api.get(path, headers=auth)) == []
    checked(api.post(path, headers=auth, json=[]), 400)
    payload = {"currency_code": "CZK", "valuation_date": "2026-11-01",
               "value": "1200000.1234567890123456789", "source": "Appraisal " * 50}
    for invalid in ({"value": "-1"}, {"value": "NaN"}, {"asset_id": 2}):
        checked(api.post(path, headers=auth, json=[{**payload, **invalid}]), 422)
    rows = checked(api.post(path, headers=auth, json=[
        payload, {**payload, "valuation_date": "2026-11-02"},
    ]))
    row_path = path + f"/{rows[0]['id']}"
    assert rows[0]["value"] == payload["value"]
    assert rows[0]["source"] == payload["source"]
    assert all(row["asset_id"] == asset["id"] for row in rows)
    assert checked(api.get(row_path, headers=auth))["id"] == rows[0]["id"]

    # The parent in the URL must match even if both assets belong to the advisor.
    other_path = f"/assets/1/valuations/{rows[0]['id']}"
    checked(api.get(other_path, headers=auth), 404)
    checked(api.patch(other_path, headers=auth, json={"value": "1"}), 404)
    assert checked(api.request("DELETE", "/assets/1/valuations", headers=auth,
                               json={"ids": [rows[0]["id"], 2]})) == {"deleted": 0}

    # Uniqueness is by asset/date, including when the second row uses another currency.
    checked(api.post(path, headers=auth, json=[
        {**payload, "valuation_date": "2026-11-03"},
        {**payload, "currency_code": "EUR"},
    ]), 409)
    assert len(checked(api.get(path, headers=auth))) == 2
    checked(api.patch(row_path, headers=auth, json={"valuation_date": "2026-11-02"}), 409)
    assert checked(api.get(row_path, headers=auth))["valuation_date"] == "2026-11-01"
    for invalid in ({"value": None}, {"value": "-1"}, {"currency_code": None}, {"asset_id": 2}):
        checked(api.patch(row_path, headers=auth, json=invalid), 422)
    checked(api.patch(row_path, headers=auth, json={"currency_code": "ZZZ"}), 409)
    updated = checked(api.patch(row_path, headers=auth, json={"value": "0", "source": None}))
    assert updated["value"] == "0" and updated["source"] is None
    checked(api.request("DELETE", path, headers=auth, json={"ids": []}), 422)
    assert checked(api.request("DELETE", path, headers=auth,
                               json={"ids": [rows[0]["id"], 2]})) == {"deleted": 1}
    checked(api.get(row_path, headers=auth), 404)
    checked(api.delete(f"/assets/{asset['id']}", headers=auth))
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM asset_valuations WHERE asset_id=%s", (asset["id"],))
        assert cur.fetchone()[0] == 0  # The remaining valuation is deleted by the FK cascade.
        cur.execute("SELECT value FROM asset_valuations WHERE id=2")
        assert cur.fetchone()[0] == 220


@pytest.mark.parametrize("advisor", [1, 3])
def test_foreign_asset_valuations_not_accessible_even_to_service_admin(api, headers, advisor):
    auth = headers(advisor)
    path = "/assets/2/valuations"
    checked(api.get(path, headers=auth), 404)
    checked(api.get(path + "/2", headers=auth), 404)
    checked(api.post(path, headers=auth, json=[{
        "currency_code": "CZK", "valuation_date": "2026-11-01", "value": "1",
    }]), 404)
    checked(api.patch(path + "/2", headers=auth, json={"value": "1"}), 404)
    checked(api.request("DELETE", path, headers=auth, json={"ids": [2]}), 404)


def test_asset_valuations_require_authentication(api):
    path = "/assets/1/valuations"
    checked(api.get(path), 401)
    checked(api.post(path, json=[{
        "currency_code": "CZK", "valuation_date": "2026-11-01", "value": "1",
    }]), 401)
    checked(api.patch(path + "/1", json={"value": "1"}), 401)
    checked(api.request("DELETE", path, json={"ids": [1]}), 401)


def test_asset_valuation_nonnegative_check_applies_in_database(direct):
    with pytest.raises(psycopg2.errors.CheckViolation):
        with direct().cursor() as cur:
            cur.execute("UPDATE asset_valuations SET value=-1 WHERE id=1")
