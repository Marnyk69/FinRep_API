import logging
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()

logger = logging.getLogger("uvicorn.error")


def env_flag(name, default=False):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


connect_args = {"options": "-c search_path=pg_catalog,public"}
# Optional: require an encrypted connection to the database, e.g. "require"
# or "verify-full". The same can be written into DATABASE_URL (?sslmode=...).
if os.getenv("DATABASE_SSLMODE", "").strip():
    connect_args["sslmode"] = os.environ["DATABASE_SSLMODE"].strip()

engine = create_engine(
    os.environ["DATABASE_URL"],
    pool_pre_ping=True,
    pool_recycle=300,
    hide_parameters=True,
    connect_args=connect_args,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def set_advisor_id(db, user_id):
    db.info["advisor_id"] = user_id
    db.execute(
        text("SELECT set_config('app.user_id', :advisor_id, true)"),
        {"advisor_id": str(user_id)},
    )


@event.listens_for(SessionLocal, "after_begin")
def set_advisor_context(session, transaction, connection):
    # SET LOCAL ends with the transaction. Reapply it after commit/refresh too.
    connection.execute(
        text("SELECT set_config('app.user_id', :advisor_id, true)"),
        {"advisor_id": str(session.info.get("advisor_id", ""))},
    )


def get_db():
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def validate_database_security():
    # The owner connection bypasses RLS. It belongs to the scheduled refresh
    # (file .env.owner), never to the API process.
    if os.getenv("OWNER_DATABASE_URL"):
        raise RuntimeError(
            "OWNER_DATABASE_URL is set in the API environment; move it to .env.owner "
            "(used only by scripts/refresh_reports.py)"
        )
    # RLS cannot protect an application connected as the table owner/superuser.
    with engine.connect() as connection:
        role = connection.execute(text("""
            SELECT session_user AS name, rolsuper, rolbypassrls, rolcreaterole,
                   EXISTS (SELECT 1 FROM pg_roles inherited
                           WHERE pg_has_role(current_user, inherited.oid, 'MEMBER')
                             AND (inherited.rolsuper OR inherited.rolbypassrls
                                  OR inherited.rolcreaterole)) AS privileged_membership
            FROM pg_roles WHERE rolname = session_user
        """)).mappings().one()
        if role["name"] != "app_backend" or role["privileged_membership"]:
            raise RuntimeError("DATABASE_URL must use app_backend without privileged role membership")
        unsafe = connection.execute(text("""
            SELECT c.relname FROM pg_class c
            WHERE c.relnamespace = 'public'::regnamespace
              AND c.relkind IN ('r', 'p')
              AND (NOT c.relrowsecurity OR pg_has_role(current_user, c.relowner, 'MEMBER'))
            UNION ALL
            SELECT viewname FROM pg_views WHERE schemaname = 'public'
            UNION ALL
            SELECT matviewname FROM pg_matviews WHERE schemaname = 'public'
        """)).scalars().all()
        if unsafe:
            raise RuntimeError("Unsafe database objects (RLS/owner/view): " + ", ".join(unsafe))

        # Whoever may create objects in schema public can plant a function that
        # the table owner later runs (report refresh, client restore) and so
        # step around RLS. PostgreSQL 13 grants this right to everyone by default.
        if connection.execute(text(
            "SELECT has_schema_privilege(current_user, 'public', 'CREATE')"
        )).scalar():
            message = ("app_backend may create objects in schema public (the PostgreSQL 13 default "
                       "for every role); remove the CREATE right in the hosting administration")
            if not env_flag("ALLOW_PUBLIC_SCHEMA_CREATE"):
                raise RuntimeError(message + ", or set ALLOW_PUBLIC_SCHEMA_CREATE=true to start anyway")
            logger.warning("%s. Started anyway because ALLOW_PUBLIC_SCHEMA_CREATE is set.", message)

        # Advisors reach the same database from the internet with BI tools, so
        # the API connection usually crosses a public network too.
        host = make_url(os.environ["DATABASE_URL"]).host or ""
        encrypted = connection.execute(text(
            "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
        )).scalar()
        if not encrypted and host not in ("", "localhost", "127.0.0.1", "::1", "db") and not host.startswith("/"):
            logger.warning(
                "The connection to the database server %s is not encrypted; add "
                "?sslmode=require to DATABASE_URL or set DATABASE_SSLMODE=require", host)
