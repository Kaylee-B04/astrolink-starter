"""
Authentication tests: employee-only login, 2FA, lockout, and session timeout.

Run from the project root:

    pip install pytest
    python -m pytest tests -v

Uses a throwaway SQLite file, so it never touches your real database.
"""
import os
import time
from datetime import datetime, timedelta, timezone

import pyotp
import pytest

PASSWORD = "Test-Password-123"


def make_user(User, username, status, secret=None):
    user = User(username=username, display_name=username,
                employment_status=status, role="operator")
    user.set_password(PASSWORD)
    if secret:
        user.totp_secret = secret
        user.is_2fa_enabled = True
    return user


@pytest.fixture()
def app(tmp_path):
    os.environ["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    os.environ["RATELIMIT_STORAGE_URI"] = "memory://"
    os.environ["SECRET_KEY"] = "test-only-secret-key"

    from app import create_app, limiter
    from app.models import db, User

    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False, SESSION_COOKIE_SECURE=False)
    limiter.enabled = False  # per-IP rate limits are checked by hand; they get in the way here

    with app.app_context():
        db.drop_all()
        db.create_all()
        db.session.add_all([
            make_user(User, "enrolled", "employed", secret=pyotp.random_base32()),
            make_user(User, "newhire", "employed"),                       # existing account, no 2FA yet
            make_user(User, "former", "left", secret=pyotp.random_base32()),
        ])
        db.session.commit()

    yield app

    with app.app_context():
        db.session.remove()
        db.drop_all()


# ---------------- helpers ----------------

def secret_of(app, username):
    from app.models import User
    with app.app_context():
        return User.query.filter_by(username=username).first().totp_secret


def is_enabled(app, username):
    from app.models import User
    with app.app_context():
        return User.query.filter_by(username=username).first().is_2fa_enabled


def set_status(app, username, status):
    from app.models import db, User
    with app.app_context():
        User.query.filter_by(username=username).first().employment_status = status
        db.session.commit()


def login_attempts(app, username, success):
    from app.models import LoginLog
    with app.app_context():
        return LoginLog.query.filter_by(username=username, success=success).count()


def login(client, username, password=PASSWORD):
    return client.post("/login", data={"username": username, "password": password})


def code_for(app, username):
    return pyotp.TOTP(secret_of(app, username)).now()


def fully_login(app, client, username="enrolled"):
    response = login(client, username)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login/verify")
    response = client.post("/login/verify", data={"code": code_for(app, username)})
    assert response.status_code == 302
    return response


def is_logged_out(client, path="/home"):
    response = client.get(path)
    return response.status_code == 302 and "/login" in response.headers["Location"]


# ---------------- 2FA must not be bypassable ----------------

def test_password_alone_is_not_enough_when_2fa_enabled(app):
    client = app.test_client()
    response = login(client, "enrolled")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login/verify")
    assert is_logged_out(client, "/home")
    assert is_logged_out(client, "/commands")


def test_correct_code_completes_login(app):
    client = app.test_client()
    fully_login(app, client)
    assert client.get("/home").status_code == 200


def test_wrong_code_is_rejected_and_logged(app):
    client = app.test_client()
    login(client, "enrolled")
    response = client.post("/login/verify", data={"code": "000000"})
    assert response.status_code == 200
    assert b"Invalid code" in response.data
    assert is_logged_out(client)
    assert login_attempts(app, "enrolled", success=False) == 1


def test_verify_page_without_password_step_goes_to_login(app):
    client = app.test_client()
    response = client.get("/login/verify")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_expired_verification_session_is_rejected(app):
    client = app.test_client()
    login(client, "enrolled")
    with client.session_transaction() as sess:
        sess["pending_2fa_at"] = time.time() - 301   # limit is 300 seconds
    response = client.post("/login/verify", data={"code": code_for(app, "enrolled")})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert is_logged_out(client)


def test_five_wrong_codes_force_a_new_login(app):
    client = app.test_client()
    login(client, "enrolled")
    for _ in range(4):
        assert client.post("/login/verify", data={"code": "000000"}).status_code == 200
    # the 5th wrong code ends the pending login
    response = client.post("/login/verify", data={"code": "000000"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    # now even the CORRECT code does nothing
    response = client.post("/login/verify", data={"code": code_for(app, "enrolled")})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert is_logged_out(client)


def test_unenrolled_employee_must_set_up_2fa_before_anything_else(app):
    client = app.test_client()
    assert login(client, "newhire").status_code == 302      # password ok, session exists

    for method, path in [("GET", "/home"), ("GET", "/stations"), ("GET", "/commands"),
                         ("POST", "/commands"), ("GET", "/command-log")]:
        response = client.open(path, method=method)
        assert response.status_code == 302, path
        assert response.headers["Location"].endswith("/2fa/setup"), path

    from app.models import CommandLog
    with app.app_context():
        assert CommandLog.query.count() == 0                # no command slipped through
    assert client.get("/2fa/setup").status_code == 200      # the setup page itself is reachable


def test_first_time_setup_then_code_required_on_next_login(app):
    client = app.test_client()
    login(client, "newhire")

    assert client.get("/2fa/setup").status_code == 200      # needs qrcode + Pillow installed
    secret = secret_of(app, "newhire")
    assert secret

    client.post("/2fa/setup", data={"code": "000000"})      # wrong code does not enable 2FA
    assert is_enabled(app, "newhire") is False

    response = client.post("/2fa/setup", data={"code": pyotp.TOTP(secret).now()})
    assert response.status_code == 302
    assert is_enabled(app, "newhire") is True
    assert client.get("/home").status_code == 200

    # log out; the next login now needs the code
    client.post("/logout")
    assert is_logged_out(client)
    response = login(client, "newhire")
    assert response.headers["Location"].endswith("/login/verify")
    assert is_logged_out(client)
    client.post("/login/verify", data={"code": pyotp.TOTP(secret).now()})
    assert client.get("/home").status_code == 200


def test_logout_ends_the_session(app):
    client = app.test_client()
    fully_login(app, client)
    client.post("/logout")
    assert is_logged_out(client)


# ---------------- employee restrictions ----------------

def test_former_employee_denied_even_with_correct_password(app):
    client = app.test_client()
    response = login(client, "former")
    assert response.status_code == 200                       # login page again, no redirect
    assert b"Invalid username or password" in response.data
    assert is_logged_out(client)
    assert login_attempts(app, "former", success=False) == 1
    assert login_attempts(app, "former", success=True) == 0


def test_former_employee_cannot_use_a_valid_code(app):
    client = app.test_client()
    login(client, "former")
    response = client.post("/login/verify", data={"code": code_for(app, "former")})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert is_logged_out(client)


def test_existing_session_ends_when_employee_leaves(app):
    client = app.test_client()
    fully_login(app, client)
    assert client.get("/home").status_code == 200
    set_status(app, "enrolled", "left")
    assert is_logged_out(client)


def test_employee_offboarded_between_password_and_code(app):
    client = app.test_client()
    login(client, "enrolled")
    set_status(app, "enrolled", "left")
    response = client.post("/login/verify", data={"code": code_for(app, "enrolled")})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert is_logged_out(client)


# ---------------- idle timeout ----------------

def minutes_ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_idle_timeout_policy_is_15_minutes(app):
    from app.auth import SESSION_TIMEOUT
    assert SESSION_TIMEOUT == timedelta(minutes=15)


def test_cookie_lifetime_matches_idle_timeout(app):
    # __init__.py sets PERMANENT_SESSION_LIFETIME; it must stay equal to SESSION_TIMEOUT in auth.py
    from app.auth import SESSION_TIMEOUT
    assert app.config["PERMANENT_SESSION_LIFETIME"] == SESSION_TIMEOUT


def test_session_expires_after_16_idle_minutes(app):
    client = app.test_client()
    fully_login(app, client)
    assert client.get("/home").status_code == 200
    with client.session_transaction() as sess:
        sess["last_active"] = minutes_ago(16)
    assert is_logged_out(client)
    assert b"inactivity" in client.get("/login").data      # user is told why


def test_session_survives_14_idle_minutes_and_activity_resets_the_clock(app):
    client = app.test_client()
    fully_login(app, client)
    with client.session_transaction() as sess:
        sess["last_active"] = minutes_ago(14)
    assert client.get("/home").status_code == 200          # still inside the window
    with client.session_transaction() as sess:             # ...and the request reset the clock
        last = datetime.fromisoformat(sess["last_active"])
    assert datetime.now(timezone.utc) - last < timedelta(minutes=1)