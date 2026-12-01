"""Calls to the calculation worker (a separate container on the internal network).

The API sends only *what* to recalculate. The worker reads the inputs from the
database itself and is the only one who writes the outputs, so the API still
has neither the owner connection nor write access to the output tables.

WORKER_URL    e.g. http://worker:8001 (not set = the function is switched off)
WORKER_TOKEN  shared secret sent as a Bearer token
"""
import json
import os
import urllib.error
import urllib.request

from fastapi import HTTPException

TIMEOUT_SECONDS = float(os.getenv("WORKER_TIMEOUT_SECONDS", "30"))


def request_projection(client_id: int):
    """Ask the worker to recalculate the outlook of one client and wait for it."""
    base, token = os.getenv("WORKER_URL", "").rstrip("/"), os.getenv("WORKER_TOKEN", "")
    if not base or not token:
        raise HTTPException(503, "The calculation worker is not configured")
    request = urllib.request.Request(
        f"{base}/projections/clients/{int(client_id)}", data=b"{}", method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 422:
            # The worker explains why this client cannot be simulated
            # (no holdings, no index returns ...). No client data in the text.
            try:
                detail = str(json.loads(exc.read().decode("utf-8"))["detail"])[:300]
            except (ValueError, KeyError, TypeError):
                detail = "The outlook cannot be calculated for this client"
            raise HTTPException(409, detail) from exc
        raise HTTPException(503, "The calculation worker failed", headers={"Retry-After": "5"}) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HTTPException(503, "The calculation worker is not available", headers={"Retry-After": "5"}) from exc
