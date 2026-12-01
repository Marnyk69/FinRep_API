import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, StatementError

from app.core.auth import token_is_active
from app.core.database import env_flag, validate_database_security
from app.core.dependencies import EXPIRES_HEADER
from app.core.middleware import BodyLimitMiddleware, TrailingSlashMiddleware
from app.routers import (
    accounts, auth, buckets, clients, account_products, account_product_flows, account_product_valuations,
    assets, asset_valuations, liabilities, liability_balances, institutions, dictionaries, currencies,
    products, product_weights, projection, reporting, report_storage,
)

load_dotenv()


@asynccontextmanager
async def lifespan(app):
    validate_database_security()
    yield


# The interactive documentation and the OpenAPI description are public pages.
# Enable them for local development with API_DOCS=true.
docs = env_flag("API_DOCS")

# Both /clients and /clients/ are served directly (TrailingSlashMiddleware).
app = FastAPI(
    title="Financial Advisor API", lifespan=lifespan, redirect_slashes=False,
    docs_url="/docs" if docs else None, redoc_url="/redoc" if docs else None,
    openapi_url="/openapi.json" if docs else None,
)

app.add_middleware(BodyLimitMiddleware, token_is_active=token_is_active)
app.add_middleware(TrailingSlashMiddleware)

# Browsers may call the API only from the listed origins, e.g.
# CORS_ORIGINS=https://app.example.com,https://bi.example.com
# Empty = no cross-origin access (frontend served from the same origin).
# Added last = outermost, so that 401/413 sent by the middlewares above also
# carry the CORS headers and the browser can read them.
cors_origins = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "").split(",") if origin.strip()]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=[EXPIRES_HEADER, "Retry-After"],
    )

for router in (
    auth.router, clients.router, accounts.router, products.router, buckets.router,
    account_products.router, account_product_flows.router, account_product_valuations.router,
    assets.router, asset_valuations.router, liabilities.router, liability_balances.router, institutions.router,
    dictionaries.router, currencies.router, product_weights.router, reporting.router, reporting.refresh_router,
    report_storage.router, projection.router,
):
    app.include_router(router)


@app.get("/")
def root():
    return {"status": "API running"}


INTEGRITY_ERRORS = {
    # Do not expose constraint details or values from another advisor's rows.
    "23503": (409, "Record is referenced by other records or refers to a missing record"),
    "23505": (409, "Record with the same key already exists"),
    "23514": (422, "Value violates a database rule"),
    "23502": (422, "Required value is missing"),
}


@app.exception_handler(IntegrityError)
async def integrity_exception_handler(request: Request, exc: IntegrityError):
    status, detail = INTEGRITY_ERRORS.get(
        getattr(exc.orig, "pgcode", None), (400, "Database constraint violation")
    )
    return JSONResponse(status_code=status, content={"detail": detail})


@app.exception_handler(DataError)
async def data_exception_handler(request: Request, exc: DataError):
    # Value out of range, text too long for the column, invalid JSON text...
    return JSONResponse(status_code=422, content={"detail": "Invalid value"})


@app.exception_handler(DBAPIError)
async def database_exception_handler(request: Request, exc: DBAPIError):
    code = getattr(exc.orig, "pgcode", None)
    if code == "42501":
        return JSONResponse(status_code=403, content={"detail": "Operation not permitted"})
    if code in ("40P01", "40001", "55P03"):
        # Deadlock / serialization failure / lock timeout: safe to repeat.
        return JSONResponse(status_code=503, content={"detail": "Conflict with a concurrent change, retry"},
                            headers={"Retry-After": "1"})
    return JSONResponse(status_code=500, content={"detail": "Database operation failed"})


@app.exception_handler(StatementError)
async def statement_exception_handler(request: Request, exc: StatementError):
    # A parameter the driver cannot send (e.g. a NUL character in a path/query value).
    return JSONResponse(status_code=422, content={"detail": "Invalid value"})
