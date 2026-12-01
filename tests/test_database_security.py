import re
from pathlib import Path

import psycopg2
import pytest
from sqlalchemy import inspect, text

from app.core.database import Base, SessionLocal, engine, validate_database_security

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("table,key,expected", [
    ("users", "id", [1]), ("clients", "id", [1]),
    ("accounts", "id", [1]), ("assets", "id", [1]), ("liabilities", "id", [1]),
    ("institutions", "id", [1, 2]), ("buckets", "id", [1, 2]), ("products", "id", [1, 2]),
    ("account_products", "id", [1]), ("account_product_flows", "id", [1]),
    ("account_product_valuations", "id", [1]), ("liability_balances", "id", [1]),
    ("asset_valuations", "id", [1]),
    ("account_ownership", "client_id", [1]), ("asset_ownership", "client_id", [1]),
    ("liability_ownership", "client_id", [1]),
    ("product_subclass_weights", "product_id", [1, 2]),
    ("product_region_weights", "product_id", [1, 2]),
    ("product_currency_weights", "product_id", [1, 2]),
    ("account_product_metrics", "advisor_id", [1]),
    ("rpt_portfolio_products", "advisor_id", [1, 1]),
    ("rpt_portfolio_summary", "advisor_id", [1, 1]),
    ("rpt_product_timeseries", "advisor_id", [1, 1, 1]),
    ("rpt_portfolio_timeseries", "advisor_id", [1, 1, 1]),
])
@pytest.mark.parametrize("role", ["app_backend", "bi_one"])
def test_rows_are_isolated(direct, table, key, expected, role):
    with direct(role).cursor() as cur:
        # A BI user cannot impersonate Bob through a custom setting.
        if role != "app_backend":
            cur.execute("SET LOCAL app.user_id = '2'")
        cur.execute(f'SELECT {key} FROM public.{table} ORDER BY {key}')
        # Direct access (BI) reads only the outputs rpt_* (upgrade.sql, api_only).
        visible = expected if role == "app_backend" or table.startswith("rpt_") else []
        assert [row[0] for row in cur.fetchall()] == visible


def test_bi_sees_only_outputs(admin, direct):
    with admin.cursor() as cur:
        cur.execute("""SELECT relname FROM pg_class
                       WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p')""")
        tables = [row[0] for row in cur.fetchall()]
        # The check in check_security.sql finds no table left visible to BI.
        check = (ROOT / "sql/check_security.sql").read_text(encoding="utf-8")
        query = re.search(r"SELECT c\.relname AS table_visible_to_bi.*?;", check, re.S).group(0)
        cur.execute(query)
        assert cur.fetchall() == []
    with direct("bi_one").cursor() as cur:
        for table in tables:
            if not table.startswith("rpt_"):
                cur.execute(f"SELECT count(*) FROM public.{table}")
                assert cur.fetchone()[0] == 0, table
        cur.execute("SELECT count(*) FROM public.rpt_portfolio_products")
        assert cur.fetchone()[0] > 0
        # Functions running with the caller's rights see no more than the login itself:
        # no flows of its own holding, no weights of the products.
        cur.execute("SELECT count(*) FROM public.calc_account_product_metrics(1, '2026-09-30', 'CZK')")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM public.holding_allocation(NULL) WHERE item_code <> 'unclassified'")
        assert cur.fetchone()[0] == 0


@pytest.mark.parametrize("statement", [
    "INSERT INTO clients(advisor_id,first_name,last_name) VALUES (2,'X','X')",
    "INSERT INTO account_ownership(account_id,client_id) VALUES (1,2)",
    "INSERT INTO account_ownership(account_id,client_id) VALUES (2,1)",
    "INSERT INTO asset_ownership(asset_id,client_id) VALUES (1,2)",
    "INSERT INTO liability_ownership(liability_id,client_id) VALUES (1,2)",
    "INSERT INTO accounts(advisor_id,account_number,currency_code,institution_id) VALUES (1,'attack','CZK',3)",
    "INSERT INTO account_products(account_id,product_id,currency_code) VALUES (1,3,'CZK')",
    "INSERT INTO account_products(account_id,product_id,currency_code,bucket_id) VALUES (1,1,'CZK',3)",
    "INSERT INTO account_products(account_id,product_id,currency_code) VALUES (2,1,'CZK')",
    "INSERT INTO products(advisor_id,title,product_class_id,currency_code,producer_id) VALUES (1,'X',1,'CZK',3)",
    "INSERT INTO products(title,product_class_id,currency_code) VALUES ('X',1,'CZK')",
    "INSERT INTO account_product_flows(account_product_id,currency_code,flow_type_id,flow_date,value) VALUES (2,'CZK',1,'2026-01-02',1)",
    "INSERT INTO account_product_valuations(account_product_id,currency_code,valuation_date,value) VALUES (2,'CZK','2026-01-02',1)",
    "INSERT INTO liability_balances(liability_id,balance_date,balance) VALUES (2,'2026-02-01',1)",
    "INSERT INTO asset_valuations(asset_id,currency_code,valuation_date,value) VALUES (2,'CZK','2026-02-01',1)",
    "UPDATE asset_valuations SET asset_id=2 WHERE id=1",
    "INSERT INTO liabilities(advisor_id,title,liability_type_id,currency_code,principal_amount,collateral_asset_id) VALUES (1,'X',1,'CZK',1,2)",
    "INSERT INTO product_subclass_weights(product_id,product_subclass_id,as_of_date,weight) VALUES (1,1,'2026-02-01',1)",
    "INSERT INTO product_region_weights(product_id,region_id,as_of_date,weight) VALUES (3,1,'2026-02-01',1)",
    "INSERT INTO product_currency_weights(product_id,currency_code,as_of_date,weight) VALUES (3,'CZK','2026-02-01',1)",
    "INSERT INTO currencies(code,name) VALUES ('USD','Dollar')",
    "INSERT INTO account_product_metrics(account_product_id,advisor_id,as_of_date,currency_code) VALUES (1,1,'2026-01-01','CZK')",
    "UPDATE clients SET advisor_id=2 WHERE id=1",
])
def test_database_rejects_unauthorized_links_and_writes(direct, statement):
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct().cursor() as cur:
            cur.execute(statement)


@pytest.mark.parametrize("role", ["bi_one", "bi_unknown", "bi_off"])
def test_bi_cannot_access_login_function(direct, role):
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct(role).cursor() as cur:
            cur.execute("SELECT * FROM public.app_login_user('bob@test.local')")


@pytest.mark.parametrize("role,advisor", [("bi_off", 1), ("bi_unknown", 1), ("app_backend", 4), ("app_backend", 999)])
def test_inactive_or_unmapped_identity_sees_nothing(direct, role, advisor):
    with direct(role, advisor).cursor() as cur:
        for table in ("users", "clients", "products", "currencies", "account_products", "asset_valuations",
                      "rpt_portfolio_products", "rpt_portfolio_summary", "rpt_product_timeseries", "rpt_portfolio_timeseries"):
            cur.execute(f"SELECT count(*) FROM public.{table}")
            assert cur.fetchone()[0] == 0


def test_no_context_and_pool_reuse(database):
    for advisor in (1, 2, None, 1):
        with SessionLocal() as db:
            if advisor:
                db.info["advisor_id"] = advisor
            expected = [advisor] if advisor else []
            assert db.execute(text("SELECT id FROM public.clients ORDER BY id")).scalars().all() == expected
            db.commit()
            # A commit starts another transaction, as happens during db.refresh().
            assert db.execute(text("SELECT id FROM public.clients ORDER BY id")).scalars().all() == expected


def test_admin_has_no_access_to_other_advisors(direct):
    with direct(advisor=3).cursor() as cur:
        cur.execute("SELECT id FROM clients")
        assert cur.fetchall() == [(3,)]
        cur.execute("SELECT id FROM products")
        assert cur.fetchall() == [(1,)]
        cur.execute("UPDATE products SET title='Admin edit' WHERE id=1")
        assert cur.rowcount == 1
        cur.execute("INSERT INTO currencies(code,name) VALUES ('USD','Dollar')")
        cur.execute("INSERT INTO product_subclass_weights(product_id,product_subclass_id,as_of_date,weight) VALUES (1,1,'2026-02-01',1)")


def test_cannot_self_promote_or_modify_shared_record(direct):
    with direct().cursor() as cur:
        for statement in (
            "UPDATE users SET is_admin=true WHERE id=1",
            "UPDATE users SET db_role='bi_two' WHERE id=1",
            "UPDATE products SET title='Attack' WHERE id=1",
            "DELETE FROM clients WHERE id=2",
            "DELETE FROM products WHERE id=1",
            "UPDATE asset_valuations SET value=0 WHERE id=2",
            "DELETE FROM asset_valuations WHERE id=2",
        ):
            cur.execute(statement)
            assert cur.rowcount == 0


def test_admin_cannot_publish_private_institution_or_link_it_from_shared_product(direct):
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct(advisor=3).cursor() as cur:
            cur.execute("INSERT INTO institutions(advisor_id,name) VALUES (3,'Private admin') RETURNING id")
            institution_id = cur.fetchone()[0]
            cur.execute("INSERT INTO products(title,product_class_id,currency_code,producer_id) VALUES ('Shared attack',1,'CZK',%s)", (institution_id,))
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with direct(advisor=3).cursor() as cur:
            cur.execute("INSERT INTO institutions(advisor_id,name) VALUES (3,'Private admin') RETURNING id")
            cur.execute("UPDATE institutions SET advisor_id=NULL WHERE id=%s", (cur.fetchone()[0],))


def test_all_source_tables_mapped_and_rls_enabled(database):
    inspector = inspect(engine)
    for table in Base.metadata.tables.values():
        actual = {c["name"]: c for c in inspector.get_columns(table.name, schema="public")}
        assert set(actual) == set(table.columns.keys()), table.name
        primary = inspector.get_pk_constraint(table.name, schema="public")["constrained_columns"]
        assert set(primary) == {c.name for c in table.primary_key}
        foreign_keys = inspector.get_foreign_keys(table.name, schema="public")
        for constraint in table.foreign_key_constraints:
            actual_fk = next(fk for fk in foreign_keys if fk["constrained_columns"] == list(constraint.columns.keys()))
            assert actual_fk["options"].get("ondelete") == constraint.ondelete, (table.name, constraint.name)
        for column in table.columns:
            assert actual[column.name]["nullable"] == column.nullable, (table.name, column.name)
            assert actual[column.name]["type"].compile(dialect=engine.dialect) == column.type.compile(dialect=engine.dialect), (table.name, column.name)
    validate_database_security()


def test_startup_rejects_disabled_rls(admin):
    with admin.cursor() as cur:
        cur.execute("ALTER TABLE clients DISABLE ROW LEVEL SECURITY")
        try:
            with pytest.raises(RuntimeError, match="clients"):
                validate_database_security()
        finally:
            cur.execute("ALTER TABLE clients ENABLE ROW LEVEL SECURITY")


def test_startup_rejects_privileged_role_membership(admin):
    with admin.cursor() as cur:
        cur.execute("CREATE ROLE test_rls_bypass BYPASSRLS")
        cur.execute("GRANT test_rls_bypass TO app_backend")
        try:
            with pytest.raises(RuntimeError, match="privileged"):
                validate_database_security()
        finally:
            cur.execute("REVOKE test_rls_bypass FROM app_backend")
            cur.execute("DROP ROLE test_rls_bypass")


def test_startup_rejects_view_that_bypasses_rls(admin):
    with admin.cursor() as cur:
        cur.execute("CREATE VIEW unsafe_clients AS SELECT * FROM clients")
        try:
            with pytest.raises(RuntimeError, match="unsafe_clients"):
                validate_database_security()
        finally:
            cur.execute("DROP VIEW unsafe_clients")


@pytest.mark.parametrize("role", ["bi_one", "bi_two", "bi_off", "bi_unknown"])
def test_bi_cannot_read_any_authentication_data(direct, role):
    with direct(role).cursor() as cur:
        cur.execute("SET LOCAL app.user_id = '1'")
        for table in ("user_credentials", "user_sessions"):
            cur.execute(f"SELECT * FROM public.{table}")
            assert cur.fetchall() == []


def test_owner_can_transfer_advisor_without_disabling_trigger(admin):
    # Test a real non-superuser table owner, not just the postgres superuser.
    with admin.cursor() as cur:
        cur.execute("CREATE ROLE transfer_owner")
        cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO transfer_owner")
        cur.execute("ALTER TABLE clients OWNER TO transfer_owner")
        try:
            cur.execute("SET ROLE transfer_owner")
            cur.execute("UPDATE clients SET advisor_id=2 WHERE id=1")
            assert cur.rowcount == 1
            cur.execute("UPDATE clients SET advisor_id=1 WHERE id=1")
        finally:
            cur.execute("RESET ROLE")
            cur.execute("ALTER TABLE clients OWNER TO postgres")
            cur.execute("REVOKE ALL ON SCHEMA public FROM transfer_owner")
            cur.execute("DROP ROLE transfer_owner")


def test_identity_functions_are_initplans_in_all_policies(admin, direct):
    with admin.cursor() as cur:
        cur.execute("SELECT qual,with_check FROM pg_policies WHERE schemaname='public'")
        for expressions in cur.fetchall():
            for expression in expressions:
                if expression is None:
                    continue
                for name in ("current_advisor_id", "current_service_admin"):
                    calls = re.findall(name + r"\(\)", expression)
                    selects = re.findall(r"SELECT\s+(?:public\.)?" + name + r"\(\)", expression)
                    assert len(calls) == len(selects), expression
    with direct().cursor() as cur:
        cur.execute("EXPLAIN (ANALYZE, FORMAT JSON) SELECT id FROM public.clients")
        plan = cur.fetchone()[0][0]["Plan"]
        initplans = [node for node in plan.get("Plans", []) if node.get("Parent Relationship") == "InitPlan"]
        assert initplans and all(node["Actual Loops"] == 1 for node in initplans)

