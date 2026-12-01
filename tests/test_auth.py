from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pyotp
import pytest
from cryptography.fernet import Fernet

from app.core import auth
from app.core.security import hash_password


def bearer(token):
    return {"Authorization": "Bearer " + token}


def login(api, user, code=None, password=None):
    data = {"username": user["email"], "password": password or user["password"]}
    if code is not None:
        data["totp_code"] = code
    return api.post("/auth/login", data=data)


def credential(admin, user):
    with admin.cursor() as cur:
        cur.execute("""SELECT failed_attempts, locked_until, totp_secret_encrypted,
                      totp_enabled_at, totp_last_step, last_login_at, password_changed_at
                      FROM user_credentials WHERE user_id=%s""", (user["id"],))
        return dict(zip([c.name for c in cur.description], cur.fetchone()))


@pytest.fixture
def clock(monkeypatch):
    instant = datetime.now(timezone.utc)
    # Stay away from the boundary, without sleeping or changing the system clock.
    value = [datetime.fromtimestamp(int(instant.timestamp()) // 30 * 30 + 5, timezone.utc)]
    monkeypatch.setattr(auth, "utc_now", lambda: value[0])
    return value


def set_enabled(admin, user, secret=None):
    secret = secret or pyotp.random_base32()
    encrypted = auth.TOTP_CIPHER.encrypt(secret.encode()).decode()
    with admin.cursor() as cur:
        cur.execute("""UPDATE user_credentials SET totp_secret_encrypted=%s,
                       totp_enabled_at=clock_timestamp(), totp_last_step=NULL
                       WHERE user_id=%s""", (encrypted, user["id"]))
    return secret


def wrong_code(secret, instant):
    valid = {pyotp.TOTP(secret).at(instant + timedelta(seconds=d)) for d in (-30, 0, 30)}
    return next(f"{n:06d}" for n in range(10) if f"{n:06d}" not in valid)


def test_session_hash_expiry_logout_and_disabled_user(api, admin, auth_user):
    result = login(api, auth_user)
    assert result.status_code == 200, result.text
    token = result.json()["access_token"]
    assert len(token) == 43
    assert result.headers["cache-control"] == "no-store"
    with admin.cursor() as cur:
        cur.execute("SELECT token_hash, expires_at, revoked_at FROM user_sessions WHERE user_id=%s",
                    (auth_user["id"],))
        digest, expires, revoked = cur.fetchone()
        assert digest == sha256(token.encode()).hexdigest()
        assert token != digest and revoked is None
        assert expires > datetime.now(timezone.utc)
    assert credential(admin, auth_user)["last_login_at"] is not None
    assert api.get("/clients/", headers=bearer(token)).status_code == 200
    assert api.post("/auth/logout", headers=bearer(token)).status_code == 204
    assert api.get("/clients/", headers=bearer(token)).status_code == 401

    token = login(api, auth_user).json()["access_token"]
    with admin.cursor() as cur:
        cur.execute("UPDATE user_sessions SET expires_at=now()-interval '1 hour' WHERE user_id=%s",
                    (auth_user["id"],))
    assert api.get("/clients/", headers=bearer(token)).status_code == 401
    token = login(api, auth_user).json()["access_token"]
    with admin.cursor() as cur:
        cur.execute("UPDATE users SET is_active=false WHERE id=%s", (auth_user["id"],))
    assert api.get("/clients/", headers=bearer(token)).status_code == 401
    assert login(api, auth_user).status_code == 401


def test_full_totp_enrollment_login_disable(api, admin, auth_user, clock):
    old_token = login(api, auth_user).json()["access_token"]
    response = api.post("/auth/totp/setup", headers=bearer(old_token),
                        json={"password": auth_user["password"]})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    secret = response.json()["secret"]
    assert pyotp.parse_uri(response.json()["provisioning_uri"]).secret == secret
    assert pyotp.parse_uri(response.json()["provisioning_uri"]).name == auth_user["email"]
    stored = credential(admin, auth_user)
    assert stored["totp_enabled_at"] is None
    assert stored["totp_secret_encrypted"] != secret
    assert auth.TOTP_CIPHER.decrypt(stored["totp_secret_encrypted"].encode()).decode() == secret

    payload = {"password": auth_user["password"], "code": wrong_code(secret, clock[0])}
    assert api.post("/auth/totp/enable", headers=bearer(old_token), json=payload).status_code == 401
    assert credential(admin, auth_user)["totp_enabled_at"] is None
    payload["code"] = pyotp.TOTP(secret).at(clock[0])
    response = api.post("/auth/totp/enable", headers=bearer(old_token), json=payload)
    assert response.status_code == 200, response.text
    new_token = response.json()["access_token"]
    assert api.get("/clients/", headers=bearer(old_token)).status_code == 401
    assert api.get("/clients/", headers=bearer(new_token)).status_code == 200
    assert credential(admin, auth_user)["totp_last_step"] == int(clock[0].timestamp()) // 30
    assert login(api, auth_user).status_code == 401
    # The confirmation code cannot be reused to log in.
    assert login(api, auth_user, payload["code"]).status_code == 401
    assert api.post("/auth/totp/setup", headers=bearer(new_token),
                    json={"password": auth_user["password"]}).status_code == 409

    clock[0] += timedelta(seconds=30)
    payload["code"] = pyotp.TOTP(secret).at(clock[0])
    response = login(api, auth_user, payload["code"])
    assert response.status_code == 200, response.text
    login_token = response.json()["access_token"]
    # Nor can the login code be reused to disable MFA.
    assert api.post("/auth/totp/disable", headers=bearer(login_token), json=payload).status_code == 401
    clock[0] += timedelta(seconds=30)
    payload["code"] = pyotp.TOTP(secret).at(clock[0])
    response = api.post("/auth/totp/disable", headers=bearer(login_token), json=payload)
    assert response.status_code == 200, response.text
    for token in (new_token, login_token):
        assert api.get("/clients/", headers=bearer(token)).status_code == 401
    assert api.get("/clients/", headers=bearer(response.json()["access_token"])).status_code == 200
    stored = credential(admin, auth_user)
    assert stored["totp_enabled_at"] is None
    assert stored["totp_secret_encrypted"] is None
    assert stored["totp_last_step"] is None
    assert login(api, auth_user).status_code == 200


@pytest.mark.parametrize("factor", ["password", "totp"])
def test_lockout_counter_survives_errors_and_correct_password_does_not_reset_it(
    api, admin, auth_user, clock, factor
):
    secret = set_enabled(admin, auth_user)
    code = wrong_code(secret, clock[0])
    # A wrong password is one point, a wrong code after the correct password
    # is four: five wrong codes lock the account, twenty wrong passwords do.
    points = auth.PASSWORD_FAILURE_POINTS if factor == "password" else auth.TOTP_FAILURE_POINTS
    assert (auth.MAX_FAILED_ATTEMPTS, auth.TOTP_FAILURE_POINTS) == (20, 4)
    for attempt in range(1, auth.MAX_FAILED_ATTEMPTS // points + 1):
        assert credential(admin, auth_user)["locked_until"] is None
        response = login(api, auth_user, code,
                         password="wrong" if factor == "password" else auth_user["password"])
        assert response.status_code == 401
        assert credential(admin, auth_user)["failed_attempts"] == attempt * points
    assert credential(admin, auth_user)["locked_until"] == clock[0] + timedelta(minutes=15)
    valid_code = pyotp.TOTP(secret).at(clock[0])
    assert login(api, auth_user, valid_code).status_code == 401
    with admin.cursor() as cur:
        cur.execute("UPDATE user_credentials SET locked_until=%s WHERE user_id=%s",
                    (clock[0] - timedelta(seconds=1), auth_user["id"]))
    assert login(api, auth_user, valid_code).status_code == 200
    stored = credential(admin, auth_user)
    assert stored["failed_attempts"] == 0 and stored["locked_until"] is None


def test_simultaneous_code_is_consumed_once(api, admin, auth_user, clock):
    secret = set_enabled(admin, auth_user)
    code = pyotp.TOTP(secret).at(clock[0])
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: login(api, auth_user, code), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 401]
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM user_sessions WHERE user_id=%s", (auth_user["id"],))
        assert cur.fetchone()[0] == 1


@pytest.mark.parametrize("offset,expected", [(-60, 401), (-30, 200), (0, 200), (30, 200), (60, 401)])
def test_totp_window(api, admin, auth_user, clock, offset, expected):
    secret = set_enabled(admin, auth_user)
    code = pyotp.TOTP(secret).at(clock[0] + timedelta(seconds=offset))
    assert login(api, auth_user, code).status_code == expected


@pytest.mark.parametrize("code", ["abcdef", "１２３４５６", "1", "1234567"])
def test_totp_malformed_codes_count_as_failures(api, admin, auth_user, code):
    set_enabled(admin, auth_user)
    assert login(api, auth_user, code).status_code == 401
    assert credential(admin, auth_user)["failed_attempts"] == auth.TOTP_FAILURE_POINTS


def test_missing_code_never_issues_session_or_resets_failures(api, admin, auth_user):
    secret = set_enabled(admin, auth_user)
    assert login(api, auth_user, wrong_code(secret, auth.utc_now())).status_code == 401
    result = login(api, auth_user)
    assert result.status_code == 401
    assert result.json()["detail"] == "Two-factor code required"
    assert credential(admin, auth_user)["failed_attempts"] == auth.TOTP_FAILURE_POINTS
    with admin.cursor() as cur:
        cur.execute("SELECT count(*) FROM user_sessions WHERE user_id=%s", (auth_user["id"],))
        assert cur.fetchone()[0] == 0


def test_password_change_in_database_revokes_sessions(api, admin, auth_user):
    token = login(api, auth_user).json()["access_token"]
    before = credential(admin, auth_user)["password_changed_at"]
    with admin.cursor() as cur:
        cur.execute("UPDATE user_credentials SET password_hash=%s WHERE user_id=%s",
                    (hash_password("new-password"), auth_user["id"]))
    assert credential(admin, auth_user)["password_changed_at"] > before
    assert api.get("/clients/", headers=bearer(token)).status_code == 401
    assert login(api, auth_user).status_code == 401
    assert login(api, auth_user, password="new-password").status_code == 200


def test_totp_reset_in_database_revokes_sessions(api, admin, auth_user, clock):
    secret = set_enabled(admin, auth_user)
    token = login(api, auth_user, pyotp.TOTP(secret).at(clock[0])).json()["access_token"]
    with admin.cursor() as cur:
        cur.execute("""UPDATE user_credentials SET totp_enabled_at=NULL,
                       totp_secret_encrypted=NULL, totp_last_step=NULL WHERE user_id=%s""",
                    (auth_user["id"],))
    assert api.get("/clients/", headers=bearer(token)).status_code == 401
    assert login(api, auth_user).status_code == 200


def test_wrong_encryption_key_fails_closed(api, admin, auth_user, monkeypatch):
    secret = set_enabled(admin, auth_user)
    monkeypatch.setattr(auth, "TOTP_CIPHER", Fernet(Fernet.generate_key()))
    response = login(api, auth_user, pyotp.TOTP(secret).now())
    assert response.status_code == 503
    assert "access_token" not in response.json()


def test_setup_requires_password_and_never_returns_secret_on_failure(api, auth_user):
    token = login(api, auth_user).json()["access_token"]
    response = api.post("/auth/totp/setup", headers=bearer(token), json={"password": "wrong"})
    assert response.status_code == 401
    assert "secret" not in response.json()
    assert api.post("/auth/totp/setup", json={"password": auth_user["password"]}).status_code == 401
    response = api.post("/auth/totp/enable", headers=bearer(token),
                        json={"password": auth_user["password"], "code": "123456"})
    assert response.status_code == 409

