"""Small ASGI middlewares: request size limit and trailing-slash normalisation."""
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

DEFAULT_BODY_LIMIT = 2 * 1024 * 1024
# A finished report may carry a PDF (20 MiB, base64 encoded) and its data.
REPORT_BODY_LIMIT = 40 * 1024 * 1024
REPORT_PATH = re.compile(r"^/clients/\d+/saved-reports/?$")


class BodyTooLarge(Exception):
    pass


def bearer_token(headers):
    scheme, _, token = headers.get(b"authorization", b"").decode("latin-1").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


class BodyLimitMiddleware:
    def __init__(self, app, token_is_active=None):
        self.app = app
        self.token_is_active = token_is_active

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        declared = int(declared) if declared is not None and declared.isdigit() else None
        limit = DEFAULT_BODY_LIMIT
        if (REPORT_PATH.match(scope["path"]) and scope["method"] == "POST"
                and (declared is None or declared > DEFAULT_BODY_LIMIT)):
            # The body is read before the endpoint checks the login. Only a
            # request with a valid session may send more than the default limit.
            token = bearer_token(headers)
            if self.token_is_active is None or not await run_in_threadpool(self.token_is_active, token):
                return await JSONResponse(
                    {"detail": "Invalid credentials"}, status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
            limit = REPORT_BODY_LIMIT
        if declared is not None and declared > limit:
            return await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)

        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:                 # chunked upload without Content-Length
                    raise BodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except BodyTooLarge:
            if not started:
                await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)


class TrailingSlashMiddleware:
    """`/clients/` and `/clients` are the same resource. Serving both directly
    avoids 307 redirects, which break behind a TLS-terminating proxy."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            if len(path) > 1 and path.endswith("/"):
                scope = dict(scope, path=path.rstrip("/") or "/")
                if scope.get("raw_path"):
                    raw = scope["raw_path"]
                    query = b""
                    if b"?" in raw:
                        raw, query = raw.split(b"?", 1)
                        query = b"?" + query
                    scope["raw_path"] = (raw.rstrip(b"/") or b"/") + query
        await self.app(scope, receive, send)
