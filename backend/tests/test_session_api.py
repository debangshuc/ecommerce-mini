"""Adversarial API tests for the T2b session endpoints: login, me, refresh,
logout, resend-confirmation (FR-4/5/7/24, specs/02/03).

Additive to the T2a suite — no existing test file or production code is touched.

Email discipline: NO confirmation email is ever triggered here. QA users are
admin-created (``email_confirm`` True/False, no email involved); the one
resend-confirmation test that reaches Supabase's resend API targets a fake
``t2b-qa-*`` mailbox. Login stamps / logout revocations hit only QA users —
except the seeded aarav test, which is a read-only login + /me (his
``student_email_confirmed_at`` is pre-seeded, so stamping is a no-op).

Cleanup: every QA auth user is tracked in the session ``qa_registry``
(conftest) and admin-deleted at session end — FK cascades remove profiles and
addresses. Re-runs stay green. No secret or token is ever printed.
"""

import pytest

from app.services.supabase import create_anon_client

from t2b_helpers import (
    ADDRESS_KEYS,
    LOGIN,
    LOGOUT,
    ME,
    QA_PASSWORD,
    REFRESH,
    RESEND,
    USER_KEYS,
    bearer,
    login_tokens,
    make_qa_user,
    qa_email,
)

SEEDED_AARAV_EMAIL = "aarav.sharma@iitp.ac.in"
SEEDED_PASSWORD = "Password1"  # public demo credential from seed.py/README


@pytest.fixture
def confirmed_user(service, fresh_phone, qa_registry):
    """A fully registered QA user (admin-created auth user + profile row)."""
    return make_qa_user(service, qa_registry, fresh_phone, confirmed=True)


# ---------------------------------------------------------------- login ----


def test_login_wrong_password_400_generic(client, confirmed_user) -> None:
    resp = client.post(LOGIN, json={
        "email": confirmed_user["email"], "password": "WrongPass999"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid email or password"


def test_login_unknown_email_400_same_generic_message(client) -> None:
    """specs/03: unknown email must be indistinguishable from a wrong password
    (no account enumeration)."""
    resp = client.post(LOGIN, json={"email": qa_email("iitp.ac.in"), "password": QA_PASSWORD})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid email or password"


def test_login_unconfirmed_user_blocked_with_exact_message(
    client, service, fresh_phone, qa_registry
) -> None:
    """FR-4: login is blocked until the email is confirmed, with the exact
    spec'd error (user created via admin API — no email involved)."""
    user = make_qa_user(service, qa_registry, fresh_phone, confirmed=False, with_profile=False)
    resp = client.post(LOGIN, json={"email": user["email"], "password": QA_PASSWORD})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Confirm your email before logging in"


def test_login_success_returns_camelcase_tokens_and_user(client, confirmed_user) -> None:
    """FR-5: success returns accessToken/refreshToken (camelCase) + user."""
    resp = client.post(LOGIN, json={"email": confirmed_user["email"], "password": QA_PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"accessToken", "refreshToken", "user"}
    assert "access_token" not in body and "refresh_token" not in body  # no snake_case leak
    assert body["accessToken"] and body["refreshToken"]
    assert body["accessToken"] != body["refreshToken"]

    user = body["user"]
    assert set(user.keys()) == USER_KEYS
    assert user["email"] == confirmed_user["email"]
    assert user["id"] == confirmed_user["id"]
    assert user["addresses"] == []
    assert user["isStudentVerified"] is True  # ac.in + student stamp set at creation


# ------------------------------------------------------------------ me ----


def test_me_without_authorization_header_401(client) -> None:
    resp = client.get(ME)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Missing bearer token"


def test_me_with_malformed_authorization_headers_401(client) -> None:
    for headers in (
        {"Authorization": "Token abc.def.ghi"},  # wrong scheme
        {"Authorization": "Bearer"},             # empty token
        {"Authorization": "Bearer not-a-jwt"},   # garbage token
    ):
        resp = client.get(ME, headers=headers)
        assert resp.status_code == 401, f"{headers['Authorization']!r} must be rejected"
        assert "detail" in resp.json()


def test_me_valid_bearer_returns_user_shape(client, confirmed_user) -> None:
    """specs/03: /me hydrates AuthContext — full User shape from a REAL login."""
    body = login_tokens(client, confirmed_user["email"])
    resp = client.get(ME, headers=bearer(body["accessToken"]))
    assert resp.status_code == 200
    user = resp.json()
    assert set(user.keys()) == USER_KEYS
    assert user["id"] == confirmed_user["id"]
    assert user["email"] == confirmed_user["email"]
    assert user["addresses"] == []


def test_me_seeded_aarav_two_addresses_with_default_flags_and_verified(client) -> None:
    """Seeded demo user (read-only): 2 addresses, exactly one default, camelCase
    Address shape, isStudentVerified true (allowlisted + confirmed)."""
    login = client.post(LOGIN, json={"email": SEEDED_AARAV_EMAIL, "password": SEEDED_PASSWORD})
    assert login.status_code == 200, f"aarav login -> {login.status_code}"

    me = client.get(ME, headers=bearer(login.json()["accessToken"]))
    assert me.status_code == 200
    user = me.json()
    assert user["fullName"] == "Aarav Sharma"
    assert user["isStudentVerified"] is True

    addresses = user["addresses"]
    assert len(addresses) == 2
    defaults = [a for a in addresses if a["isDefault"]]
    assert len(defaults) == 1, "exactly one default address (specs/02)"
    for address in addresses:
        assert set(address.keys()) == ADDRESS_KEYS
        assert "full_name" not in address and "is_default" not in address


def test_me_token_for_auth_user_without_profile_401(client, service, fresh_phone, qa_registry) -> None:
    """A confirmed auth user with NO profiles row must 401 cleanly (not 500):
    get_user succeeds, the profile lookup fails."""
    user = make_qa_user(service, qa_registry, fresh_phone, confirmed=True, with_profile=False)
    res = create_anon_client().auth.sign_in_with_password({
        "email": user["email"], "password": QA_PASSWORD})
    assert res.session is not None
    resp = client.get(ME, headers=bearer(res.session.access_token))
    assert resp.status_code == 401
    assert "Profile not found" in resp.json()["detail"]


# -------------------------------------------------------------- refresh ----


def test_refresh_rotates_both_tokens(client, confirmed_user) -> None:
    """T2b acceptance: refresh rotates tokens — both values must differ from
    the pair that was issued at login."""
    body = login_tokens(client, confirmed_user["email"])
    resp = client.post(REFRESH, json={"refreshToken": body["refreshToken"]})
    assert resp.status_code == 200, f"refresh -> {resp.status_code}"
    out = resp.json()
    assert set(out.keys()) == {"accessToken", "refreshToken"}
    assert "access_token" not in out and "refresh_token" not in out
    assert out["accessToken"] != body["accessToken"]
    assert out["refreshToken"] != body["refreshToken"]


def test_refresh_garbage_token_401(client) -> None:
    resp = client.post(REFRESH, json={"refreshToken": "not-a-real-refresh-token"})
    assert resp.status_code == 401
    assert "detail" in resp.json()


def test_refresh_immediate_replay_returns_usable_pair(client, confirmed_user) -> None:
    """Adversarial observation, documented (NOT a backend bug): replaying the
    just-rotated refresh token immediately still succeeds. Supabase's default
    refresh-token REUSE INTERVAL (~10s) accepts instant replays so apiFetch's
    401-refresh-retry flow survives network hiccups; rejecting replays is a
    Supabase Auth settings change, not backend code — specs/03 only promises a
    session refresh. The contract that MUST hold even on replay: a well-formed
    rotated pair."""
    body = login_tokens(client, confirmed_user["email"])
    first = client.post(REFRESH, json={"refreshToken": body["refreshToken"]})
    assert first.status_code == 200
    replay = client.post(REFRESH, json={"refreshToken": body["refreshToken"]})
    assert replay.status_code == 200, (
        "documented platform behavior: reuse inside Supabase's default refresh-token "
        "reuse window is accepted (tightening this is a Supabase Auth setting)"
    )
    out = replay.json()
    assert set(out.keys()) == {"accessToken", "refreshToken"}
    assert out["accessToken"] and out["refreshToken"]
    assert out["accessToken"] != out["refreshToken"]


# --------------------------------------------------------------- logout ----


def test_logout_returns_ok_and_revokes_session(client, confirmed_user) -> None:
    """specs/03: logout returns {ok: true} and revokes the session server-side
    (the refresh token must die with it)."""
    body = login_tokens(client, confirmed_user["email"])
    resp = client.post(LOGOUT, headers=bearer(body["accessToken"]))
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}

    replay = client.post(REFRESH, json={"refreshToken": body["refreshToken"]})
    assert replay.status_code == 401, "logout must revoke the session server-side"


def test_logout_requires_valid_bearer(client) -> None:
    assert client.post(LOGOUT).status_code == 401
    resp = client.post(LOGOUT, headers={"Authorization": "Bearer garbage-token"})
    assert resp.status_code == 401
    assert "detail" in resp.json()


# --------------------------------------------------- resend-confirmation ----


def test_resend_unknown_email_ok_never_leaks_existence(client) -> None:
    """FR-24: unknown email still answers 200 {ok: true} — no account probing."""
    resp = client.post(RESEND, json={"email": qa_email("iitp.ac.in")})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_resend_known_unconfirmed_then_immediate_second_429(
    client, service, fresh_phone, qa_registry
) -> None:
    """FR-24: known unconfirmed user -> 200 once, then the ~60s per-email
    cooldown turns an immediate second resend into 429. Unique QA email keeps
    the in-memory cooldown from colliding with other tests."""
    user = make_qa_user(service, qa_registry, fresh_phone, confirmed=False, with_profile=False)

    first = client.post(RESEND, json={"email": user["email"]})
    assert first.status_code == 200
    assert first.json() == {"ok": True}

    second = client.post(RESEND, json={"email": user["email"]})
    assert second.status_code == 429, "immediate second resend must hit the cooldown"
    assert "detail" in second.json()


def test_resend_confirmed_user_ok(client, confirmed_user) -> None:
    """A confirmed user has nothing to re-send: still 200 {ok: true} (never
    leak account state)."""
    resp = client.post(RESEND, json={"email": confirmed_user["email"]})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
