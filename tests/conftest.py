"""Integration tests use only the disposable local PostgreSQL 13 container."""
import os
from pathlib import Path

import psycopg2
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url

TEST_URL = os.getenv("TEST_DATABASE_URL")
# Never load the developer's .env/real database during tests.
os.environ["DATABASE_URL"] = "postgresql://app_backend:crm-local-tests@127.0.0.1:55432/crm_test"
os.environ["TOTP_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")
os.environ["LOGIN_RATE_LIMIT"] = "0"      # the limit has its own test
os.environ["LOGIN_ACCOUNT_RATE_LIMIT"] = "0"          # likewise
os.environ["REPORT_REFRESH_COOLDOWN_SECONDS"] = "0"   # likewise
os.environ["API_DOCS"] = "true"           # the OpenAPI description is tested
os.environ.pop("CORS_ORIGINS", None)
# The API must refuse to start with the owner connection in its environment.
os.environ.pop("OWNER_DATABASE_URL", None)
os.environ.pop("ALLOW_PUBLIC_SCHEMA_CREATE", None)
os.environ.pop("DATABASE_SSLMODE", None)

from app.core.database import engine
from app.core.security import hash_password

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database():
    if not TEST_URL:
        pytest.skip("Set TEST_DATABASE_URL to the disposable local crm_test database")
    url = make_url(TEST_URL)
    if (url.host, url.port, url.database, url.username) != ("127.0.0.1", 55432, "crm_test", "postgres"):
        pytest.fail("Tests only allow postgres@127.0.0.1:55432/crm_test")
    connection = psycopg2.connect(TEST_URL)
    connection.autocommit = True
    with connection.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        for filename in (
            "schema.sql", "auth.sql", "auth.sql", "reporting.sql", "reporting.sql",
            "security.sql", "security.sql", "cascade_delete.sql", "cascade_delete.sql",
            "projection.sql", "projection.sql", "calc.sql", "calc.sql", "report_storage.sql", "report_storage.sql",
            "upgrade.sql", "upgrade.sql",
        ):
            cur.execute((ROOT / "sql" / filename).read_text(encoding="utf-8-sig"))
        for role in ("app_backend", "bi_one", "bi_two", "bi_off", "bi_unknown"):
            cur.execute("""
                DO $$ BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '%s') THEN
                        CREATE ROLE %s LOGIN PASSWORD 'crm-local-tests';
                    END IF;
                END $$;
            """ % (role, role))
        cur.execute("""
            GRANT USAGE ON SCHEMA public TO app_backend, bi_one, bi_two, bi_off, bi_unknown;
            GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_backend;
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_backend;
            GRANT SELECT ON ALL TABLES IN SCHEMA public TO bi_one, bi_two, bi_off, bi_unknown;
        """)
        password_hash = hash_password("test-password")
        cur.execute("""
            INSERT INTO users(email, db_role, is_admin, is_active)
            VALUES ('alice@test.local', 'bi_one', false, true),
                   ('bob@test.local', 'bi_two', false, true),
                   ('admin@test.local', NULL, true, true),
                   ('inactive@test.local', 'bi_off', false, false);
        """)
        cur.execute("INSERT INTO user_credentials(user_id,password_hash) SELECT id,%s FROM users", (password_hash,))
        cur.execute((ROOT / "tests/seed.sql").read_text(encoding="utf-8"))
    yield connection
    engine.dispose()
    connection.close()


@pytest.fixture
def admin(database):
    return database


@pytest.fixture
def api(database):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        yield client


@pytest.fixture
def headers(database):
    from app.core.auth import issue_session
    from app.core.database import SessionLocal
    def for_user(user_id):
        with SessionLocal() as db:
            token = issue_session(db, user_id)["access_token"]
            db.commit()
        return {"Authorization": "Bearer " + token}
    return for_user


@pytest.fixture
def auth_user(admin):
    with admin.cursor() as cur:
        cur.execute("INSERT INTO users(email) VALUES ('mfa@test.local') RETURNING id")
        user_id = cur.fetchone()[0]
        cur.execute("INSERT INTO user_credentials(user_id,password_hash) VALUES (%s,%s)",
                    (user_id, hash_password("test-password")))
    yield {"id": user_id, "email": "mfa@test.local", "password": "test-password"}
    with admin.cursor() as cur:
        cur.execute("DELETE FROM users WHERE id=%s", (user_id,))


@pytest.fixture
def direct(database):
    connections = []
    def connect(role="app_backend", advisor=1):
        conn = psycopg2.connect(
            dbname="crm_test", host="127.0.0.1", port=55432,
            user=role, password="crm-local-tests",
        )
        connections.append(conn)
        if role == "app_backend":
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.user_id', %s, true)", (str(advisor),))
        return conn
    yield connect
    for conn in connections:
        conn.rollback()
        conn.close()

