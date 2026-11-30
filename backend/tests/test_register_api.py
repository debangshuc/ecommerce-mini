"""Adversarial API tests for POST /api/auth/register (T2b; FR-2/3/4/6, specs/02/03).

Additive to the T2a suite — no existing test file or production code is touched.

Email discipline: these tests never trigger a confirmation email except the
ONE sanctioned real anon-key sign_up test (custom SMTP is configured; the
recipient is a fake ``t2b-qa-*`` address). Everything else runs on the admin
path via ``demo_auto_confirm`` patched True in-process (never on disk).

Cleanup: every auth user and directly-inserted otp_codes row is tracked in the
session ``qa_registry`` (conftest) and swept at session end, so re-runs stay
green. No .env secret is ever printed; JWTs minted via the real APP_SECRET
stay in-process and out of assertion messages.
"""

import secrets

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.core.security import validate_password
from app.main import app
from app.services.profile import find_auth_user_by_email
from app.services.supabase import get_service_client

from t2b_helpers import (
    QA_PASSWORD,
    USER_KEYS,
    bearer,
    craft_verify_token,
    insert_otp_row,
    login_tokens,
    patch_auto_confirm,
    pick_category_slugs,
    qa_email,
    register_confirmed_user,
    register_payload,
    request_verify_token,
    track_otp_row,
    track_registered_user,
    track_user,
)

REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
ME = "/api/auth/me"


def _newest_otp_row(service, phone: str) -> dict:
    rows = (
        service.table("otp_codes")
        .select("id,consumed,used_for_register")
        .eq("phone", phone)
        .order("expires_at", desc=True)
        .limit(1)
        .execute()
        .data
    )
    assert rows, "expected an otp_codes row for the test phone"
    return rows[0]


# --------------------------------------------------------------- happy path --


def test_register_happy_path_admin_confirmation_full_chain(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """demo_auto_confirm path: register -> profile row -> immediate login ->
    /me with camelCase payload and isStudentVerified TRUE (FR-4/6/7)."""
    patch_auto_confirm(monkeypatch)
    slugs = pick_category_slugs(service)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email("iitp.ac.in").upper()  # mixed case on purpose

    resp = client.post(REGISTER, json=register_payload(
        email=email, phone=phone, verify_token=token, category_slugs=slugs))
    assert resp.status_code == 200, f"register -> {resp.status_code}"
    assert set(resp.json().keys()) == {"message"}
    assert resp.json()["message"] == "Account created. You can log in now."

    email = email.lower()
    rows = service.table("profiles").select("*").eq("email", email).execute().data
    assert len(rows) == 1, "exactly one profile row must exist for the new user"
    profile = rows[0]
    assert profile["full_name"] == "QA T2b User"
    assert profile["email"] == email, "email must be stored lowercased"
    assert profile["phone"] == phone
    assert profile["category_picks"] == slugs
    track_user(qa_registry, email, profile["id"])

    login = client.post(LOGIN, json={"email": email, "password": QA_PASSWORD})
    assert login.status_code == 200, "auto-confirmed user must be able to log in immediately"
    body = login.json()
    assert set(body.keys()) == {"accessToken", "refreshToken", "user"}
    assert body["accessToken"] and body["refreshToken"]
    assert body["accessToken"] != body["refreshToken"]

    me = client.get(ME, headers=bearer(body["accessToken"]))
    assert me.status_code == 200, f"me -> {me.status_code}"
    user = me.json()
    assert set(user.keys()) == USER_KEYS
    assert "full_name" not in user and "is_student_verified" not in user  # no snake_case leak
    assert user["id"] == profile["id"]
    assert user["email"] == email
    assert user["fullName"] == "QA T2b User"
    assert user["college"] == "QA College"
    assert user["addresses"] == []  # fresh user has no addresses
    assert user["isStudentVerified"] is True  # *.ac.in allowlisted + confirmed (FR-7)


def test_register_gmail_user_not_student_verified_and_college_optional(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """FR-7: non-allowlisted domain -> isStudentVerified False; omitted college
    serializes as \"\" (frontend User.college is a string)."""
    patch_auto_confirm(monkeypatch)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email("gmail.com")

    resp = client.post(REGISTER, json=register_payload(
        email=email, phone=phone, verify_token=token,
        category_slugs=pick_category_slugs(service), college=None))
    assert resp.status_code == 200, f"register -> {resp.status_code}"
    track_registered_user(service, qa_registry, email)

    body = login_tokens(client, email)
    me = client.get(ME, headers=bearer(body["accessToken"]))
    assert me.status_code == 200
    user = me.json()
    assert user["isStudentVerified"] is False
    assert user["college"] == ""
    assert user["addresses"] == []


# ----------------------------------------------------------- password (FR-6) --


@pytest.mark.parametrize("bad_password", ["short", "alllowercase1", "NoDigitsHere"])
def test_register_weak_passwords_rejected_400(client, bad_password) -> None:
    """FR-6: >=8 chars, >=1 uppercase, >=1 digit. The password check runs
    BEFORE the token check, so with a garbage token the 400 detail must be the
    password message — proving the rule itself rejected the password."""
    resp = client.post(REGISTER, json=register_payload(
        phone="9700000001", verify_token="garbage", category_slugs=["anything"],
        password=bad_password))
    assert resp.status_code == 400, f"{bad_password!r} must be rejected"
    assert "password" in resp.json()["detail"].lower()


def test_password_without_lowercase_is_valid_per_fr6(client) -> None:
    """Guard against over-tightening: FR-6 requires length + uppercase + digit
    ONLY — lowercase is not part of the rule. \"NOLOWER1\" satisfies FR-6, so
    the API must fail LATER (garbage token here), never on the password step."""
    validate_password("NOLOWER1")  # unit level: must not raise
    validate_password("Abcdefg1")  # 8-char lower boundary
    resp = client.post(REGISTER, json=register_payload(
        phone="9700000002", verify_token="garbage", category_slugs=["anything"],
        password="NOLOWER1"))
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid or expired verification token", (
        "a no-lowercase password must pass FR-6 validation and die on the token instead"
    )


# ----------------------------------------------------------- verify token ----


def test_register_garbage_wrong_secret_and_wrong_purpose_tokens_400(client) -> None:
    jti = "00000000-0000-0000-0000-000000000000"
    cases = {
        "garbage string": "not-a-jwt",
        "wrong signing secret": craft_verify_token(
            "9700000003", jti,
            secret="qa-wrong-signing-secret-not-from-env-0123456789abcdef"),
        "wrong purpose": craft_verify_token("9700000003", jti, purpose="login"),
    }
    for label, token in cases.items():
        resp = client.post(REGISTER, json=register_payload(
            phone="9700000003", verify_token=token, category_slugs=["anything"]))
        assert resp.status_code == 400, f"{label} token must be rejected"
        assert resp.json()["detail"] == "Invalid or expired verification token"


def test_register_expired_token_400(client, service, fresh_phone, qa_registry) -> None:
    """Crafted with the REAL APP_SECRET but expired -> 400 (specs/03: 10-min TTL)."""
    phone = fresh_phone()
    row_id = insert_otp_row(service, phone)
    track_otp_row(qa_registry, row_id)
    token = craft_verify_token(phone, row_id, expired=True)
    resp = client.post(REGISTER, json=register_payload(
        email=qa_email("gmail.com"), phone=phone, verify_token=token,
        category_slugs=pick_category_slugs(service)))
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid or expired verification token"


def test_register_token_bound_to_different_phone_400(client, service, fresh_phone) -> None:
    """specs/03: the token proves phone ownership — a token minted for phone A
    must be rejected for phone B, and must NOT be burned by the attempt."""
    phone_a = fresh_phone()
    token = request_verify_token(client, phone_a)
    phone_b = fresh_phone()

    resp = client.post(REGISTER, json=register_payload(
        email=qa_email("gmail.com"), phone=phone_b, verify_token=token,
        category_slugs=pick_category_slugs(service)))
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Verification token does not match this phone"
    assert _newest_otp_row(service, phone_a)["used_for_register"] is False, (
        "a phone-mismatched attempt must not consume the token (claim happens later)"
    )


def test_register_verify_token_is_single_use(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """specs/02/03: the jti's otp row is marked used_for_register on first
    successful register; a second register with that jti must be rejected."""
    patch_auto_confirm(monkeypatch)
    slugs = pick_category_slugs(service)

    phone_a = fresh_phone()
    token_a = request_verify_token(client, phone_a)
    email1 = qa_email("iitp.ac.in")
    first = client.post(REGISTER, json=register_payload(
        email=email1, phone=phone_a, verify_token=token_a, category_slugs=slugs))
    assert first.status_code == 200, f"first register -> {first.status_code}"
    track_registered_user(service, qa_registry, email1)

    row_a = _newest_otp_row(service, phone_a)
    assert row_a["used_for_register"] is True, "first register must mark the otp row used"

    # Second attempt: a *valid, unburned-looking* token for a fresh phone B,
    # but carrying the ALREADY-USED jti — isolates the single-use check from
    # the phone-match and duplicate checks.
    phone_b = fresh_phone()
    row_b_id = insert_otp_row(service, phone_b)
    track_otp_row(qa_registry, row_b_id)
    token_b = craft_verify_token(phone_b, row_a["id"])

    second = client.post(REGISTER, json=register_payload(
        email=qa_email("gmail.com"), phone=phone_b, verify_token=token_b,
        category_slugs=slugs))
    assert second.status_code == 400
    assert second.json()["detail"] == "verification token already used"
    assert _newest_otp_row(service, phone_b)["used_for_register"] is False


# ------------------------------------------------------------- categories ----


def test_register_unknown_category_slug_400_and_token_not_burned(client, service, fresh_phone) -> None:
    """FR-3: picks must all be seeded slugs; a rejected attempt must not
    consume the verify token (category check runs before the claim)."""
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    resp = client.post(REGISTER, json=register_payload(
        email=qa_email("gmail.com"), phone=phone, verify_token=token,
        category_slugs=["bogus-cat"]))
    assert resp.status_code == 400
    assert "bogus-cat" in resp.json()["detail"]
    assert _newest_otp_row(service, phone)["used_for_register"] is False


def test_register_empty_category_slugs_400(client, service, fresh_phone, qa_registry) -> None:
    """FR-2/FR-3: at least one category pick is required (empty and
    whitespace-only lists both)."""
    phone = fresh_phone()
    for slugs in ([], ["", "   "]):
        row_id = insert_otp_row(service, phone)
        track_otp_row(qa_registry, row_id)
        token = craft_verify_token(phone, row_id)
        resp = client.post(REGISTER, json=register_payload(
            email=qa_email("gmail.com"), phone=phone, verify_token=token,
            category_slugs=slugs))
        assert resp.status_code == 400, f"{slugs!r} must be rejected"
        assert resp.json()["detail"] == "Pick at least one category"
    assert _newest_otp_row(service, phone)["used_for_register"] is False


# ------------------------------------------------------------------ phone ----


@pytest.mark.parametrize("bad_phone", ["12345", "abcdefghij", "9700"])
def test_register_malformed_phone_400(client, bad_phone) -> None:
    """specs/02: phones normalize to bare 10-digit Indian numbers; anything
    else is a 400 before any other check."""
    resp = client.post(REGISTER, json=register_payload(
        phone=bad_phone, verify_token="garbage", category_slugs=["anything"]))
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Enter a valid 10-digit Indian mobile number"


# ------------------------------------------------------------ duplicates ----


def test_register_duplicate_email_400(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """specs/02: dup-check runs BEFORE the auth user is created — a second
    register with the same email must 400 and leave exactly one profile."""
    patch_auto_confirm(monkeypatch)
    user = register_confirmed_user(client, service, qa_registry, fresh_phone, monkeypatch)

    phone2 = fresh_phone()
    token2 = request_verify_token(client, phone2)
    second = client.post(REGISTER, json=register_payload(
        email=user["email"], phone=phone2, verify_token=token2,
        category_slugs=pick_category_slugs(service)))
    assert second.status_code == 400
    assert second.json()["detail"] == "Email or phone already registered"

    rows = service.table("profiles").select("id").eq("email", user["email"]).execute().data
    assert len(rows) == 1, "duplicate attempt must not create a second profile"
    assert _newest_otp_row(service, phone2)["used_for_register"] is False, (
        "the dup-check precedes the claim, so the second token stays usable"
    )


def test_register_duplicate_phone_400_via_crafted_token(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """The API refuses new OTPs for registered phones (409), so a token bound
    to the already-registered phone is crafted via a direct otp_codes insert +
    jwt.encode — the dup-check must still catch the phone."""
    patch_auto_confirm(monkeypatch)
    user = register_confirmed_user(client, service, qa_registry, fresh_phone, monkeypatch)

    assert client.post(
        "/api/auth/otp/send", json={"phone": user["phone"]}
    ).status_code == 409, "precondition: API refuses OTPs for registered phones"

    row_id = insert_otp_row(service, user["phone"])
    track_otp_row(qa_registry, row_id)
    token = craft_verify_token(user["phone"], row_id)

    resp = client.post(REGISTER, json=register_payload(
        email=qa_email("gmail.com"), phone=user["phone"], verify_token=token,
        category_slugs=pick_category_slugs(service)))
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Email or phone already registered"
    assert _newest_otp_row(service, user["phone"])["used_for_register"] is False


# ------------------------------------------------------------ schema/422 ----


def test_register_missing_required_fields_422(client) -> None:
    base = register_payload(phone="9700000006", verify_token="garbage", category_slugs=["anything"])
    for field in ("verifyToken", "fullName", "categorySlugs"):
        body = dict(base)
        body.pop(field)
        resp = client.post(REGISTER, json=body)
        assert resp.status_code == 422, f"missing {field} must be a schema error"
        assert "detail" in resp.json()


# ----------------------------------------------- compensating delete (02) ----


def test_register_profile_insert_failure_triggers_compensating_delete(
    client, service, fresh_phone, qa_registry, monkeypatch
) -> None:
    """specs/02: when the profiles INSERT fails, the just-created auth user
    must be deleted (compensating action) and register must surface 500."""
    patch_auto_confirm(monkeypatch)
    slugs = pick_category_slugs(service)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email("gmail.com")

    sb = get_service_client()
    real_table = sb.table

    class _ProfilesInsertBoom:
        """Delegates everything to the real builder — except insert()."""

        def __init__(self, builder):
            self._builder = builder

        def select(self, *a, **kw):
            return self._builder.select(*a, **kw)

        def insert(self, *a, **kw):
            raise APIError({"message": "QA-forced profiles insert failure", "code": "P0001"})

        def __getattr__(self, item):
            return getattr(self._builder, item)

    def _table(name, *a, **kw):
        builder = real_table(name, *a, **kw)
        return _ProfilesInsertBoom(builder) if name == "profiles" else builder

    with monkeypatch.context() as m:  # restored before the assertions below
        m.setattr(sb, "table", _table)
        resp = client.post(REGISTER, json=register_payload(
            email=email, phone=phone, verify_token=token, category_slugs=slugs))

    assert resp.status_code == 500, "profile-insert failure must surface 500"
    assert "Registration failed" in resp.json()["detail"]

    assert find_auth_user_by_email(email) is None, (
        "compensating action: the auth user must be deleted when the profile insert fails"
    )
    assert service.table("profiles").select("id").eq("email", email).execute().data == []

    # Registry fallback: if production ever fails to compensate, the session
    # sweep still removes the orphan (and the assert above already flagged it).
    track_user(qa_registry, email, None)


# ----------------------------------------------------------- adversarial ----


def test_register_email_with_embedded_quote_is_400_never_500(
    client, service, fresh_phone, qa_registry
) -> None:
    """Adversarial: the email is a plain schema-valid string that gets
    interpolated into a PostgREST ``or_`` filter and passed to GoTrue. A
    double quote inside it must end as a 400 through whatever layer rejects it
    (filter, GoTrue validation) — never a 500 — and must never create an auth
    user. Uses its own TestClient so a server-side 500 would surface as a
    status code instead of a raised exception."""
    phone = fresh_phone()
    row_id = insert_otp_row(service, phone)
    track_otp_row(qa_registry, row_id)
    token = craft_verify_token(phone, row_id)
    evil_email = f't2b-qa-"x{secrets.token_hex(3)}@gmail.com'

    with TestClient(app, raise_server_exceptions=False) as evil_client:
        resp = evil_client.post(REGISTER, json=register_payload(
            email=evil_email, phone=phone, verify_token=token,
            category_slugs=pick_category_slugs(service)))

    assert resp.status_code == 400, (
        f"a quoted email must be a 400, got {resp.status_code}"
    )
    assert find_auth_user_by_email(evil_email) is None


# ------------------------------------------------- real sign_up (the only one) --


def test_register_real_signup_path_sends_confirmation_and_blocks_login(
    client, service, fresh_phone, qa_registry
) -> None:
    """The suite's SINGLE real anon-key sign_up test (custom SMTP configured;
    recipient is a fake t2b-qa-* mailbox). DEMO_AUTO_CONFIRM is left at its
    real .env value. Covers specs/02 + FR-4 end-to-end: profile created,
    message says to confirm, and login is blocked with the exact spec message."""
    slugs = pick_category_slugs(service)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email("iitp.ac.in")

    resp = client.post(REGISTER, json=register_payload(
        email=email, phone=phone, verify_token=token, category_slugs=slugs))
    assert resp.status_code == 200, f"register -> {resp.status_code}"
    assert resp.json()["message"] == "Account created. Confirm your email before logging in."

    track_registered_user(service, qa_registry, email)
    rows = service.table("profiles").select("id").eq("email", email).execute().data
    assert len(rows) == 1, "sign_up path must still create the profile row"

    login = client.post(LOGIN, json={"email": email, "password": QA_PASSWORD})
    assert login.status_code == 400, "unconfirmed sign_up user must not be able to log in"
    assert login.json()["detail"] == "Confirm your email before logging in"
