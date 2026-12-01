"""Limits of login attempts.

1. Per address: LOGIN_RATE_LIMIT attempts in LOGIN_RATE_WINDOW_SECONDS.
2. Per address and account: LOGIN_ACCOUNT_RATE_LIMIT *failed* attempts in
   LOGIN_ACCOUNT_RATE_WINDOW_SECONDS. One source therefore gives up long before
   it could push the account-wide counter in the database to the lock; locking
   somebody else's account takes several addresses. A successful login clears
   the counter, so the owner of the account is not slowed down.

Counters live in the memory of each worker process, so the effective limits are
multiplied by the number of workers. They complement, not replace, a limit on
the reverse proxy. Behind a proxy set FORWARDED_ALLOW_IPS to the address the
proxy connects from (see .env.example); otherwise every user appears to come
from the proxy and shares one counter.
"""
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

LIMIT = int(os.getenv("LOGIN_RATE_LIMIT", "20"))            # attempts; 0 disables the limit
WINDOW = int(os.getenv("LOGIN_RATE_WINDOW_SECONDS", "300"))
ACCOUNT_LIMIT = int(os.getenv("LOGIN_ACCOUNT_RATE_LIMIT", "5"))     # failures; 0 disables the limit
ACCOUNT_WINDOW = int(os.getenv("LOGIN_ACCOUNT_RATE_WINDOW_SECONDS", "900"))
# Minimum time between two report recalculations started by one advisor.
REFRESH_COOLDOWN = int(os.getenv("REPORT_REFRESH_COOLDOWN_SECONDS", "10"))   # 0 disables

_attempts = defaultdict(deque)
_account_failures = defaultdict(deque)
_last_refresh = {}
_lock = threading.Lock()


def client_address(request: Request):
    return request.client.host if request.client else "unknown"


def _prune(counters, now, window):
    if len(counters) > 10000:                                # forget idle keys
        for stale in [k for k, v in counters.items() if not v or now - v[-1] > window]:
            del counters[stale]


def limit_login_attempts(request: Request):
    if LIMIT <= 0:
        return
    key = client_address(request)
    now = time.monotonic()
    with _lock:
        _prune(_attempts, now, WINDOW)
        attempts = _attempts[key]
        while attempts and now - attempts[0] > WINDOW:
            attempts.popleft()
        if len(attempts) >= LIMIT:
            retry_after = max(1, int(WINDOW - (now - attempts[0])))
            raise HTTPException(429, "Too many login attempts", headers={"Retry-After": str(retry_after)})
        attempts.append(now)


def check_account_failures(address, email):
    """Refuse further attempts of one address on one account after too many failures.

    The answer does not depend on whether the account exists."""
    if ACCOUNT_LIMIT <= 0:
        return
    now = time.monotonic()
    with _lock:
        failures = _account_failures.get((address, email))
        if not failures:
            return
        while failures and now - failures[0] > ACCOUNT_WINDOW:
            failures.popleft()
        if len(failures) >= ACCOUNT_LIMIT:
            retry_after = max(1, int(ACCOUNT_WINDOW - (now - failures[0])))
            raise HTTPException(429, "Too many login attempts", headers={"Retry-After": str(retry_after)})


def record_account_failure(address, email):
    if ACCOUNT_LIMIT <= 0:
        return
    now = time.monotonic()
    with _lock:
        _prune(_account_failures, now, ACCOUNT_WINDOW)
        _account_failures[(address, email)].append(now)


def clear_account_failures(address, email):
    with _lock:
        _account_failures.pop((address, email), None)


def limit_report_refresh(advisor_id):
    if REFRESH_COOLDOWN <= 0:
        return
    now = time.monotonic()
    with _lock:
        last = _last_refresh.get(advisor_id)
        if last is not None and now - last < REFRESH_COOLDOWN:
            retry_after = max(1, int(REFRESH_COOLDOWN - (now - last)) + 1)
            raise HTTPException(429, "Reports were recalculated a moment ago",
                                headers={"Retry-After": str(retry_after)})
        _last_refresh[advisor_id] = now
