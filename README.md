# Financial Advisor API

The backend of a bachelor's thesis project on client reporting for financial
advisors. It tracks clients, accounts, investment products, cash flows,
valuations, assets, and liabilities. It uses those records to calculate
portfolio value, returns (XIRR and TWR), allocation, and net worth. The API
provides data for building reports and stores templates, layouts, and completed
reports with an optional PDF.

| Directory | Contents |
| --- | --- |
| [app/](app/) | FastAPI REST API, SQLAlchemy models, and Pydantic validation |
| [sql/](sql/) | PostgreSQL schema, calculations, and access policies |
| [worker/](worker/) | Czech National Bank exchange rates, index return imports, and portfolio projections |
| [tests/](tests/) | Tests and synthetic test data |

Authentication uses database-backed sessions and supports TOTP two-factor
authentication. Row-level security (RLS) isolates each advisor's data. The
worker uses a separate database connection. Portfolio projections compare
the current and proposed allocations using historical monthly returns and show
how much of the portfolio the simulation covers. The sources for each return
series are listed in [sql/projection.sql](sql/projection.sql).

## Local setup

Run the commands from the project root. This setup uses Docker, Docker Compose,
Python, and an empty local PostgreSQL 13 database.

1. Copy [.env.example](.env.example) to `.env` and
   [.env.owner.example](.env.owner.example) to `.env.owner`. Set the database
   owner's password in both `POSTGRES_PASSWORD` and `OWNER_DATABASE_URL`.
   Choose a separate password for the `app_backend` role and set it in
   `DATABASE_URL`. Percent-encode special characters in passwords used in
   connection URLs. The commands below generate `TOTP_ENCRYPTION_KEY` and
   `WORKER_TOKEN`, respectively.

   ```sh
   python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. Start the database, copy the initialization scripts into its container,
   and open `psql`. The commands use the database name and owner from the
   example configuration. Run the `cp` and `psql` commands after
   `pg_isready` reports `accepting connections`.

   ```sh
   docker compose --profile local-db up -d db
   docker compose --profile local-db exec db pg_isready -h 127.0.0.1
   docker compose --profile local-db cp sql db:/tmp/dbapi-sql
   docker compose --profile local-db exec db psql -U crm_owner -d FincareDB -v ON_ERROR_STOP=1
   ```

3. In `psql`, run the scripts and create the application role with limited
   privileges. When `\password` prompts you, enter the `app_backend` password
   you chose in step 1.

   ```sql
   \i /tmp/dbapi-sql/schema.sql
   \i /tmp/dbapi-sql/auth.sql
   \i /tmp/dbapi-sql/reporting.sql
   \i /tmp/dbapi-sql/security.sql
   \i /tmp/dbapi-sql/cascade_delete.sql
   \i /tmp/dbapi-sql/projection.sql
   \i /tmp/dbapi-sql/calc.sql
   \i /tmp/dbapi-sql/report_storage.sql
   \i /tmp/dbapi-sql/upgrade.sql

   CREATE ROLE app_backend LOGIN;
   \password app_backend
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   GRANT USAGE ON SCHEMA public TO app_backend;
   GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_backend;
   GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_backend;
   INSERT INTO currencies (code, name) VALUES ('CZK', 'Czech koruna');
   \q
   ```

4. Start the API and worker. To verify that the API is running, send a
   `GET /` request to [localhost:8080](http://localhost:8080/). To enable the
   interactive documentation at `/docs`, set `API_DOCS=true` in `.env` before
   starting the API.

   ```sh
   docker compose --profile local-db up -d --build
   ```

### Local test account

To test sign-in, create an account with an example email address. Run the
command below and enter a test password when prompted to generate its hash.

```sh
docker compose exec api python -c "from getpass import getpass; from app.core.security import hash_password; print(hash_password(getpass()))"
```

Connect to `psql` as the database owner and run the commands below to create
the user. Paste the generated hash when prompted.

```sql
\prompt 'Argon2id hash: ' password_hash
WITH new_user AS (
    INSERT INTO users (email, is_admin) VALUES ('demo@example.com', true)
    RETURNING id
)
INSERT INTO user_credentials (user_id, password_hash)
SELECT id, :'password_hash' FROM new_user;
```

Call `POST /auth/login` with the email address and test password. Include the
access token in the `Authorization: Bearer <token>` header on protected requests.

## Tests

Install the dependencies from `requirements-dev.txt` and run
`python -m pytest -q`. Tests that do not require a database can run on their own.
For integration tests, set `TEST_DATABASE_URL` to connect as `postgres` to a
dedicated local database named `crm_test` at `127.0.0.1:55432`. The test suite
replaces that database's `public` schema when it runs.
