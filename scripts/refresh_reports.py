"""Scheduled maintenance: recalculate reporting outputs and remove dead sessions.

The job reads OWNER_DATABASE_URL from .env.owner. The connection must have
table owner privileges. Restrict CREATE on the public schema to trusted roles.
"""
import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path

import psycopg2
from dotenv import load_dotenv

LOCK_TIMEOUT = "10min"   # how long to wait for a running refresh / API change
RETRIES = 3              # deadlock with a concurrent API change: safe to repeat

# Roles (other than the owner and superusers) that may create objects in public.
CREATE_ON_PUBLIC = """
    SELECT r.rolname FROM pg_catalog.pg_roles r
    WHERE pg_catalog.has_schema_privilege(r.oid, 'public', 'CREATE')
      AND NOT r.rolsuper AND r.rolname !~ '^pg_'
      AND NOT pg_catalog.pg_has_role(r.oid, (
              SELECT c.relowner FROM pg_catalog.pg_class c
              WHERE c.oid = 'public.rpt_portfolio_products'::pg_catalog.regclass), 'USAGE')
    ORDER BY 1
"""


def is_true(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", type=date.fromisoformat, default=None)
    parser.add_argument("--currency", default="CZK")
    parser.add_argument("--allow-public-create", action="store_true",
                        help="run even though other roles may create objects in schema public")
    args = parser.parse_args()
    if not (len(args.currency) == 3 and args.currency.isascii() and args.currency.isalpha()):
        parser.error("--currency must be a three-letter code")

    # The owner connection has its own file; `.env` is only a fallback for
    # installations that have not separated it yet.
    load_dotenv(Path(__file__).resolve().parents[1] / ".env.owner")
    load_dotenv()
    url = os.getenv("OWNER_DATABASE_URL")
    if not url:
        sys.exit("Set OWNER_DATABASE_URL (file .env.owner) to the table owner connection")

    # pg_catalog first: an object in public can then never shadow a built-in.
    connection = psycopg2.connect(url, options="-c search_path=pg_catalog,public")
    try:
        connection.autocommit = True  # the procedure runs in its own transaction
        with connection.cursor() as cur:
            cur.execute("SELECT session_user = 'app_backend'")
            if cur.fetchone()[0]:
                sys.exit("OWNER_DATABASE_URL must not be the app_backend connection")

            cur.execute(CREATE_ON_PUBLIC)
            roles = [row[0] for row in cur.fetchall()]
            if roles:
                message = ("Roles that may create objects in schema public: " + ", ".join(roles)
                           + ". They could plant code that this refresh runs as the table owner.")
                if not (args.allow_public_create or is_true(os.getenv("ALLOW_PUBLIC_SCHEMA_CREATE"))):
                    sys.exit(message + " Remove the CREATE right, or pass --allow-public-create.")
                print("WARNING: " + message, file=sys.stderr)

            # The procedure takes a table lock, so two refreshes never overlap.
            # A lock held by a read-only (BI) login cannot block it.
            cur.execute("SET lock_timeout = %s", (LOCK_TIMEOUT,))
            for attempt in range(1, RETRIES + 1):
                try:
                    cur.execute(
                        "CALL public.refresh_metrics(%s::date, %s::char(3))",
                        (args.as_of or date.today(), args.currency.upper()),
                    )
                    break
                except psycopg2.Error as exc:
                    if exc.pgcode == "55P03":            # lock_not_available
                        sys.exit("Another refresh is still running")
                    if exc.pgcode not in ("40P01", "40001") or attempt == RETRIES:
                        raise
                    time.sleep(2 * attempt)              # deadlock / serialization failure
            cur.execute("""
                DELETE FROM public.user_sessions
                WHERE expires_at < now() - interval '1 day'
                   OR revoked_at < now() - interval '1 day'
            """)
            print(f"{date.today()} refresh ok, removed sessions: {cur.rowcount}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
