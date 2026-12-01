"""Tests of the changes made after the API review."""
import base64
import os
import subprocess
import time
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pyotp
import pytest

from app.core import ratelimit

ROOT = Path(__file__).resolve().parents[1]
PASSLIB_HASH = "$argon2id$v=19$m=65536,t=3,p=4$0fpfC0FIqZUyhrBWKiVkDA$F4ucGoDJlw5jI/bgKJtgJ8O1Pp5WYPOsKyrU3VIFIqg"


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def login(api, email, password, code=None):
    data = {"username": email, "password": password}
    if code:
        data["totp_code"] = code
    return api.post("/auth/login", data=data)


# ------------------------------------------------------------ ownership
@pytest.mark.parametrize("resource,payload", [
    ("accounts", {"account_number": "share-sum", "currency_code": "CZK"}),
    ("assets", {"title": "Share house", "currency_code": "CZK", "asset_subclass_id": 1, "purchase_value": "1"}),
    ("liabilities", {"title": "Share loan", "currency_code": "CZK", "liability_type_id": 1, "principal_amount": "1"}),
])
def test_ownership_shares_never_exceed_one(api, headers, resource, payload):
    auth = headers(1)
    second = checked(api.post("/clients", headers=auth, json={"first_name": "Second", "last_name": "Owner"}))["id"]
    third = checked(api.post("/clients", headers=auth, json={"first_name": "Third", "last_name": "Owner"}))["id"]
    obj = checked(api.post(f"/clients/1/{resource}", headers=auth, json=payload))
    owners = f"/{resource}/{obj['id']}/owners"
    try:
        checked(api.put(f"{owners}/{second}", headers=auth, json={"ownership_share": "0.01"}), 409)
        checked(api.put(f"{owners}/1", headers=auth, json={"ownership_share": "0.6"}))
        checked(api.put(f"{owners}/{second}", headers=auth, json={"ownership_share": "0.41"}), 409)
        checked(api.put(f"{owners}/{second}", headers=auth, json={"ownership_share": "0.4"}))
        checked(api.put(f"{owners}/1", headers=auth, json={"ownership_share": "0.61"}), 409)
        # The same owner may be changed within the free remainder.
        checked(api.put(f"{owners}/{second}", headers=auth, json={"ownership_share": "0.3"}))

        # Whole list at once.
        both = [{"client_id": 1, "ownership_share": "0.5"}, {"client_id": second, "ownership_share": "0.5"}]
        checked(api.put(owners, headers=auth, json=both + [{"client_id": third, "ownership_share": "0.1"}]), 422)
        checked(api.put(owners, headers=auth, json=both + [both[0]]), 422)
        checked(api.put(owners, headers=auth, json=[]), 422)
        checked(api.put(owners, headers=auth, json=[{"client_id": 2, "ownership_share": "1"}]), 404)   # foreign client
        checked(api.put(owners, headers=headers(2), json=both), 404)                                # foreign record
        rows = checked(api.put(owners, headers=auth, json=[
            {"client_id": second, "ownership_share": "0.25"}, {"client_id": third, "ownership_share": "0.75"},
        ]))
        assert [(r["client_id"], Decimal(r["ownership_share"])) for r in rows] == [
            (second, Decimal("0.25")), (third, Decimal("0.75"))]
        assert checked(api.get(owners, headers=auth)) == rows
        # A rejected list changes nothing.
        checked(api.put(owners, headers=auth, json=[{"client_id": 2, "ownership_share": "1"}]), 404)
        assert checked(api.get(owners, headers=auth)) == rows
    finally:
        checked(api.delete(f"/{resource}/{obj['id']}", headers=auth))
        for client in (second, third):
            checked(api.delete(f"/clients/{client}", headers=auth))


# ------------------------------------------------- clients: archive, paging
def test_archived_clients_are_hidden_by_default_and_lists_are_paged(api, headers):
    auth = headers(1)
    ids = [checked(api.post("/clients", headers=auth, json={"first_name": f"P{i}", "last_name": "Paging"}))["id"]
           for i in range(3)]
    try:
        checked(api.patch(f"/clients/{ids[0]}", headers=auth, json={"is_active": False}))
        listed = {row["id"] for row in checked(api.get("/clients", headers=auth))}
        assert ids[0] not in listed and {ids[1], ids[2]} <= listed
        everyone = checked(api.get("/clients?include_archived=true", headers=auth))
        assert set(ids) <= {row["id"] for row in everyone}
        # The archived client is still reachable directly (to restore it).
        assert checked(api.get(f"/clients/{ids[0]}", headers=auth))["is_active"] is False

        first = checked(api.get("/clients?include_archived=true&limit=2", headers=auth))
        rest = checked(api.get("/clients?include_archived=true&limit=2&offset=2", headers=auth))
        assert len(first) == 2 and [r["id"] for r in first + rest][:len(everyone)] == [r["id"] for r in everyone][:len(first + rest)]
        assert not {r["id"] for r in first} & {r["id"] for r in rest}
        for bad in ("limit=0", "limit=10001", "offset=-1", "limit=x"):
            checked(api.get("/clients?" + bad, headers=auth), 422)
        for path in ("/products", "/buckets", "/institutions", "/regions", "/clients/1/accounts",
                     "/accounts/1/account-products", "/account-products/1/flows",
                     "/account-products/1/valuations", "/assets/1/valuations",
                     "/liabilities/1/balances", "/report-templates", "/clients/1/saved-reports"):
            assert len(checked(api.get(path + "?limit=1", headers=auth))) <= 1, path
            checked(api.get(path + "?limit=0", headers=auth), 422)
    finally:
        for client in ids:
            checked(api.delete(f"/clients/{client}", headers=auth))


# ----------------------------------------------------- slashes, CORS, sizes
def test_both_slash_forms_work_without_redirect_and_cors_is_off(api, headers):
    auth = headers(1)
    for path in ("/clients", "/clients/", "/products", "/products/", "/clients/1", "/clients/1/",
                 "/clients/1/accounts/", "/currencies/", "/regions/"):
        response = api.get(path, headers=auth, follow_redirects=False)
        assert response.status_code == 200, (path, response.status_code)
    preflight = api.options("/clients", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-origin" not in api.get(
        "/clients", headers={**auth, "Origin": "https://evil.example"}).headers


def test_request_size_limits(api, headers):
    auth = headers(1)
    big = {"first_name": "A", "last_name": "B", "note": "x" * (2 * 1024 * 1024 + 10)}
    checked(api.post("/clients", headers=auth, json=big), 413)
    many = [{"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-01-01", "value": "1"}] * 5001
    checked(api.post("/account-products/1/flows", headers=auth, json=many), 422)
    checked(api.request("DELETE", "/account-products/1/flows", headers=auth,
                        json={"ids": list(range(1, 5002))}), 422)


# -------------------------------------------------------------- validation
def test_input_validation(api, headers):
    auth = headers(1)
    tomorrow = (date.today() + timedelta(days=3)).isoformat()
    valuations = "/account-products/1/valuations"
    row = {"currency_code": "CZK", "valuation_date": "2026-10-10", "value": "1"}
    for bad in ({**row, "value": "-1"}, {**row, "valuation_date": tomorrow},
                {**row, "valuation_date": "1800-01-01"}, {**row, "value": "1" + "0" * 30},
                {**row, "value": "0." + "1" * 30}, {**row, "value": "NaN"},
                {**row, "source": "a\x00b"}):
        checked(api.post(valuations, headers=auth, json=[bad]), 422)
    flows = "/account-products/1/flows"
    flow = {"currency_code": "CZK", "flow_type_id": 1, "flow_date": "2026-10-10", "value": "5"}
    created = checked(api.post(flows, headers=auth, json=[flow]))
    # The flow type gives the direction and the calculation takes the absolute
    # amount, so a deposit / withdrawal must be entered as a positive number.
    for bad in ("-5", "0"):
        checked(api.post(flows, headers=auth, json=[flow, {**flow, "value": bad}]), 422)
        checked(api.post(flows, headers=auth, json=[{**flow, "flow_type_id": 2, "value": bad}]), 422)
        checked(api.patch(flows, headers=auth, json=[{"id": created[0]["id"], "value": bad}]), 422)
    assert [row["value"] for row in checked(api.get(flows, headers=auth)) if row["id"] == created[0]["id"]] == ["5"]
    checked(api.request("DELETE", flows, headers=auth, json={"ids": [created[0]["id"]]}))
    checked(api.post(flows, headers=auth, json=[{**flow, "flow_date": tomorrow}]), 422)

    for bad in ({"first_name": "", "last_name": "X"}, {"first_name": "   ", "last_name": "X"},
                {"first_name": "A" * 201, "last_name": "X"}, {"first_name": "A\x00", "last_name": "X"},
                {"first_name": "A", "last_name": "X", "note": "n" * 10001},
                {"first_name": "A", "last_name": "X", "birth_date": tomorrow}):
        checked(api.post("/clients", headers=auth, json=bad), 422)
    checked(api.patch("/clients/1", headers=auth, json={"first_name": ""}), 422)
    checked(api.post("/products", headers=auth, json={
        "title": "", "product_class_id": 1, "currency_code": "CZK"}), 422)
    # Full NUMERIC precision is still accepted and returned unchanged.
    ok = checked(api.post(valuations, headers=auth, json=[{**row, "value": "1.12345678901234567890"}]))
    assert ok[0]["value"] == "1.12345678901234567890"
    checked(api.request("DELETE", valuations, headers=auth, json={"ids": [ok[0]["id"]]}))


def test_database_errors_have_meaningful_status(api, headers):
    auth = headers(1)
    # product 1 is used by a holding
    checked(api.delete("/products/1", headers=headers(3)), 409)
    checked(api.post("/account-products/1/flows", headers=auth, json=[
        {"currency_code": "CZK", "flow_type_id": 999999, "flow_date": "2026-01-01", "value": "1"}]), 409)
    assert checked(api.get("/products/1", headers=auth))["id"] == 1


# -------------------------------------------------------------- allocation
def test_allocation_report(api, headers, admin):
    auth = headers(1)
    with admin.cursor() as cur:
        cur.execute("DELETE FROM rpt_client_allocation WHERE client_id IN (1, 2)")
        cur.execute("""INSERT INTO rpt_client_allocation
            (advisor_id,client_id,dimension,item_code,item_name,sort_order,value_czk,weight,as_of_date) VALUES
            (1,1,'region','europe','Evropa',2,60.5,0.605,'2026-09-30'),
            (1,1,'region','usa','USA',1,39.5,0.395,'2026-09-30'),
            (1,1,'currency','CZK','CZK',NULL,100,1,'2026-09-30'),
            (2,2,'region','asia','Asie',1,7,1,'2026-09-30')""")
    try:
        rows = checked(api.get("/clients/1/reports/allocation", headers=auth))
        assert [(r["dimension"], r["item_code"]) for r in rows] == [
            ("currency", "CZK"), ("region", "usa"), ("region", "europe")]
        region = checked(api.get("/clients/1/reports/allocation?dimension=region", headers=auth))
        assert [r["item_code"] for r in region] == ["usa", "europe"]
        assert region[1]["value_czk"] == "60.5" and region[1]["weight"] == "0.605"
        assert sum(Decimal(r["weight"]) for r in region) == 1
        assert checked(api.get("/clients/1/reports/allocation?dimension=class", headers=auth)) == []
        checked(api.get("/clients/1/reports/allocation?dimension=other", headers=auth), 422)
        checked(api.get("/clients/2/reports/allocation", headers=auth), 404)
        checked(api.get("/clients/1/reports/allocation"), 401)
        assert [r["item_code"] for r in checked(api.get("/clients/2/reports/allocation", headers=headers(2)))] == ["asia"]
    finally:
        with admin.cursor() as cur:
            cur.execute("DELETE FROM rpt_client_allocation WHERE client_id IN (1, 2)")


# ----------------------------------------------------------- report storage
def test_report_layout_with_revisions(api, headers):
    auth, path = headers(1), "/clients/1/report-layout"
    assert checked(api.get(path, headers=auth)) is None
    checked(api.put(path, headers=auth, json={"document": {"a": 1}, "revision": 1}), 409)
    first = checked(api.put(path, headers=auth, json={"document": {"blocks": ["summary"]}}))
    assert first["revision"] == 1 and first["document"] == {"blocks": ["summary"]}
    checked(api.put(path, headers=auth, json={"document": {"a": 1}}), 409)            # exists, no revision
    second = checked(api.put(path, headers=auth, json={"document": {"blocks": []}, "revision": 1}))
    assert second["revision"] == 2
    checked(api.put(path, headers=auth, json={"document": {"stale": True}, "revision": 1}), 409)
    assert checked(api.get(path, headers=auth))["document"] == {"blocks": []}
    checked(api.put(path, headers=auth, json={"document": [1]}), 422)
    checked(api.put(path, headers=auth, json={"document": {"t": "a\x00"}}), 422)
    for actor in (2, 3):                                                               # other advisor, admin
        checked(api.get(path, headers=headers(actor)), 404)
        checked(api.put(path, headers=headers(actor), json={"document": {}}), 404)
        checked(api.delete(path, headers=headers(actor)), 404)
    checked(api.delete(path, headers=auth))
    checked(api.delete(path, headers=auth), 404)


def test_report_templates_are_private(api, headers):
    auth = headers(1)
    created = checked(api.post("/report-templates", headers=auth, json={"name": "Roční", "document": {"x": 1}}))
    path = f"/report-templates/{created['id']}"
    try:
        assert created["revision"] == 1 and created["document"] == {"x": 1}
        listing = checked(api.get("/report-templates", headers=auth))
        assert created["id"] in {row["id"] for row in listing} and "document" not in listing[0]
        checked(api.post("/report-templates", headers=auth, json={"name": "", "document": {}}), 422)
        updated = checked(api.patch(path, headers=auth, json={"name": "Pololetní", "revision": 1}))
        assert (updated["name"], updated["revision"], updated["document"]) == ("Pololetní", 2, {"x": 1})
        checked(api.patch(path, headers=auth, json={"document": {"y": 2}, "revision": 1}), 409)
        checked(api.patch(path, headers=auth, json={"document": {"y": 2}}), 422)
        for actor in (2, 3):
            other = headers(actor)
            assert created["id"] not in {row["id"] for row in checked(api.get("/report-templates", headers=other))}
            checked(api.get(path, headers=other), 404)
            checked(api.patch(path, headers=other, json={"name": "Hack", "revision": 2}), 404)
            checked(api.delete(path, headers=other), 404)
        # The same name is free for another advisor.
        theirs = checked(api.post("/report-templates", headers=headers(2), json={"name": "Pololetní", "document": {}}))
        checked(api.delete(f"/report-templates/{theirs['id']}", headers=headers(2)))
    finally:
        checked(api.delete(path, headers=auth))
    checked(api.get(path, headers=auth), 404)


def test_saved_reports_are_immutable_snapshots(api, headers, direct):
    auth, base = headers(1), "/clients/1/saved-reports"
    pdf = b"%PDF-1.7\n" + bytes(range(256)) * 4
    body = {"title": "Report Q3", "as_of_date": "2026-09-30", "currency_code": "CZK",
            "document": {"summary": {"end_value": "110.12"}}}
    plain = checked(api.post(base, headers=auth, json=body))
    with_pdf = checked(api.post(base, headers=auth, json={
        **body, "title": "Report Q3 PDF", "pdf_base64": base64.b64encode(pdf).decode()}))
    try:
        assert (plain["has_pdf"], with_pdf["has_pdf"], plain["created_by"]) == (False, True, 1)
        listing = checked(api.get(base, headers=auth))
        assert [row["id"] for row in listing][:2] == [with_pdf["id"], plain["id"]]      # newest first
        assert "document" not in listing[0]
        detail = checked(api.get(f"{base}/{plain['id']}", headers=auth))
        assert detail["document"] == body["document"] and detail["has_pdf"] is False
        download = api.get(f"{base}/{with_pdf['id']}/pdf", headers=auth)
        assert download.status_code == 200 and download.content == pdf
        assert download.headers["content-type"] == "application/pdf"
        checked(api.get(f"{base}/{plain['id']}/pdf", headers=auth), 404)

        for bad in ({**body, "pdf_base64": "not base64 !"},
                    {**body, "pdf_base64": base64.b64encode(b"<html>").decode()},
                    {**body, "title": ""}, {**body, "currency_code": "czk"},
                    {**body, "document": "text"}):
            checked(api.post(base, headers=auth, json=bad), 422)
        checked(api.post(base, headers=auth, json={**body, "currency_code": "ZZZ"}), 409)
        # No update of a finished report: neither an endpoint nor an RLS policy.
        for method in ("PUT", "PATCH"):
            checked(api.request(method, f"{base}/{plain['id']}", headers=auth, json=body), 405)
        conn = direct("app_backend", 1)
        with conn.cursor() as cur:
            cur.execute("UPDATE client_reports SET title='changed' WHERE id=%s", (plain["id"],))
            assert cur.rowcount == 0
        conn.rollback()

        for actor in (2, 3):
            other = headers(actor)
            checked(api.get(base, headers=other), 404)
            checked(api.get(f"{base}/{plain['id']}", headers=other), 404)
            checked(api.get(f"{base}/{with_pdf['id']}/pdf", headers=other), 404)
            checked(api.delete(f"{base}/{plain['id']}", headers=other), 404)
            checked(api.post(base, headers=other, json=body), 404)
        # A report of client 1 is not reachable through another client of the advisor.
        mine = checked(api.post("/clients", headers=auth, json={"first_name": "R", "last_name": "Other"}))["id"]
        checked(api.get(f"/clients/{mine}/saved-reports/{plain['id']}", headers=auth), 404)
        checked(api.delete(f"/clients/{mine}/saved-reports/{plain['id']}", headers=auth), 404)
        checked(api.delete(f"/clients/{mine}", headers=auth))
        # The API sees the advisor's own reports; a BI login reads only the outputs rpt_*.
        for role, expected in (("app_backend", 2), ("bi_one", 0), ("bi_two", 0)):
            with direct(role).cursor() as cur:
                cur.execute("SELECT count(*) FROM client_reports WHERE id IN %s", ((plain["id"], with_pdf["id"]),))
                assert cur.fetchone()[0] == expected
    finally:
        for row in (plain, with_pdf):
            checked(api.delete(f"{base}/{row['id']}", headers=auth))
    checked(api.get(f"{base}/{plain['id']}", headers=auth), 404)


def test_reports_disappear_with_the_client(api, headers, admin):
    auth = headers(1)
    client = checked(api.post("/clients", headers=auth, json={"first_name": "Gone", "last_name": "Client"}))["id"]
    checked(api.put(f"/clients/{client}/report-layout", headers=auth, json={"document": {}}))
    checked(api.post(f"/clients/{client}/saved-reports", headers=auth, json={
        "title": "T", "as_of_date": "2026-01-01", "currency_code": "CZK", "document": {}}))
    checked(api.delete(f"/clients/{client}", headers=auth))
    with admin.cursor() as cur:
        for table in ("client_report_layouts", "client_reports"):
            cur.execute(f"SELECT count(*) FROM {table} WHERE client_id=%s", (client,))
            assert cur.fetchone()[0] == 0


# --------------------------------------------------------------------- auth
def test_login_ignores_email_case_and_rejects_nul(api, auth_user):
    assert login(api, "  MFA@Test.Local ", auth_user["password"]).status_code == 200
    assert login(api, auth_user["email"], "bad\x00").status_code == 401
    assert login(api, "a\x00@test.local", "x").status_code == 401
    assert login(api, "x" * 400 + "@test.local", "x").status_code == 401


def test_login_rate_limit(api, auth_user, monkeypatch):
    monkeypatch.setattr(ratelimit, "LIMIT", 3)
    monkeypatch.setattr(ratelimit, "_attempts", type(ratelimit._attempts)(ratelimit._attempts.default_factory))
    for _ in range(3):
        assert login(api, "nobody@test.local", "x").status_code == 401
    blocked = login(api, auth_user["email"], auth_user["password"])
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    # Other endpoints are not limited.
    assert api.get("/clients").status_code == 401


def test_password_change(api, auth_user, admin):
    old = login(api, auth_user["email"], auth_user["password"]).json()["access_token"]
    second = login(api, auth_user["email"], auth_user["password"]).json()["access_token"]
    auth = {"Authorization": "Bearer " + old}
    new_password = "a-much-better-password"
    checked(api.post("/auth/password", json={"current_password": "x", "new_password": new_password}), 401)
    for bad in ({"current_password": auth_user["password"], "new_password": "short"},
                {"current_password": auth_user["password"], "new_password": auth_user["password"] + ""},
                {"new_password": new_password}):
        checked(api.post("/auth/password", headers=auth, json=bad), 422)
    checked(api.post("/auth/password", headers=auth,
                     json={"current_password": "wrong", "new_password": new_password}), 401)
    token = checked(api.post("/auth/password", headers=auth,
                             json={"current_password": auth_user["password"], "new_password": new_password}))
    # Every earlier session is gone, the returned one works.
    for stale in (old, second):
        assert api.get("/clients", headers={"Authorization": "Bearer " + stale}).status_code == 401
    assert api.get("/clients", headers={"Authorization": "Bearer " + token["access_token"]}).status_code == 200
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 401
    assert login(api, auth_user["email"], new_password).status_code == 200
    with admin.cursor() as cur:
        cur.execute("SELECT password_hash FROM user_credentials WHERE user_id=%s", (auth_user["id"],))
        assert cur.fetchone()[0].startswith("$argon2id$")


def test_password_change_requires_second_factor(api, auth_user):
    token = login(api, auth_user["email"], auth_user["password"]).json()["access_token"]
    auth = {"Authorization": "Bearer " + token}
    secret = checked(api.post("/auth/totp/setup", headers=auth, json={"password": auth_user["password"]}))["secret"]
    totp = pyotp.TOTP(secret)
    token = checked(api.post("/auth/totp/enable", headers=auth, json={
        "password": auth_user["password"], "code": totp.now()}))["access_token"]
    auth = {"Authorization": "Bearer " + token}
    body = {"current_password": auth_user["password"], "new_password": "another-long-password"}
    response = api.post("/auth/password", headers=auth, json=body)
    assert response.status_code == 401 and response.json()["detail"] == "Two-factor code required"
    checked(api.post("/auth/password", headers=auth, json={**body, "code": "000000"}), 401)
    # The code used to enable 2FA cannot be replayed; the next step works.
    code = totp.at(time.time() + 30)
    checked(api.post("/auth/password", headers=auth, json={**body, "code": code}))


def test_login_removes_dead_sessions(api, auth_user, admin):
    for _ in range(3):
        token = login(api, auth_user["email"], auth_user["password"]).json()["access_token"]
    api.post("/auth/logout", headers={"Authorization": "Bearer " + token})
    with admin.cursor() as cur:
        cur.execute("UPDATE user_sessions SET expires_at = now() - interval '1 minute' "
                    "WHERE id = (SELECT min(id) FROM user_sessions WHERE user_id=%s)", (auth_user["id"],))
    assert login(api, auth_user["email"], auth_user["password"]).status_code == 200
    with admin.cursor() as cur:
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE revoked_at IS NULL AND expires_at > now())
                       FROM user_sessions WHERE user_id=%s""", (auth_user["id"],))
        assert cur.fetchone() == (2, 2)


def test_passlib_hashes_still_verify():
    from app.core.security import hash_password, verify_password
    hashed = hash_password("test-password")
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert verify_password("test-password", hashed) and not verify_password("x", hashed)
    # Hash written by passlib 1.7.4 before the library was replaced.
    assert verify_password("test-password", PASSLIB_HASH) and not verify_password("x", PASSLIB_HASH)
    assert verify_password("x", "not-a-hash") is False


# ------------------------------------------------------------ scheduled job
def test_refresh_script(admin, api, headers):
    env = {**os.environ, "OWNER_DATABASE_URL": os.environ["TEST_DATABASE_URL"]}
    with admin.cursor() as cur:
        cur.execute("""INSERT INTO user_sessions(user_id, token_hash, expires_at, created_at)
                       VALUES (1, repeat('f', 64), now() - interval '2 days', now() - interval '3 days')""")
    run = subprocess.run([sys.executable, str(ROOT / "scripts/refresh_reports.py"), "--as-of", "2026-09-30"],
                         env=env, capture_output=True, text=True, cwd=ROOT)
    assert run.returncode == 0, run.stderr
    assert "refresh ok" in run.stdout
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM user_sessions WHERE token_hash = repeat('f', 64)")
        assert cur.fetchone()[0] == 0
    refused = subprocess.run(
        [sys.executable, str(ROOT / "scripts/refresh_reports.py")], capture_output=True, text=True, cwd=ROOT,
        env={**env, "OWNER_DATABASE_URL": os.environ["DATABASE_URL"]})
    assert refused.returncode != 0 and "app_backend" in refused.stderr
    # Outputs remain readable through the API after the refresh.
    checked(api.get("/clients/1/reports/portfolio/summary", headers=headers(1)))
