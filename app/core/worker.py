"""Client for the calculation worker."""
import json
import os
import urllib.error
import urllib.request

from fastapi import HTTPException

TIMEOUT_SECONDS = float(os.getenv("WORKER_TIMEOUT_SECONDS", "30"))


def request_projection(client_id: int):
    """Ask the worker to recalculate the outlook of one client."""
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
            try:
                detail = str(json.loads(exc.read().decode("utf-8"))["detail"])[:300]
            except (ValueError, KeyError, TypeError):
                detail = "The outlook cannot be calculated for this client"
            raise HTTPException(409, detail) from exc
        raise HTTPException(503, "The calculation worker failed", headers={"Retry-After": "5"}) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HTTPException(503, "The calculation worker is not available", headers={"Retry-After": "5"}) from exc
