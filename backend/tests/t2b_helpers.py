"""Shared helpers for the T2b (register/login/session) adversarial tests.

Additive to the T2a suite — nothing here touches production code or existing
test files. Secrets discipline: verify tokens / access tokens minted here are
used in-process only and never printed; assertion messages carry status codes
and shapes, never bodies of token endpoints.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import jwt

try:  # conftest is importable as a top-level module under pytest's prepend mode
    from conftest import QA_EMAIL_PREFIX
except ImportError:  # pragma: no cover — unusual runners; keep the namespace
    QA_EMAIL_PREFIX = "t2b-qa-"

from app.core.config import get_settings
from app.core.security import TOKEN_ALGORITHM, TOKEN_PURPOSE, OTP_TTL_MINUTES, hash_otp

REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
ME = "/api/auth/me"
REFRESH = "/api/auth/refresh"
LOGOUT = "/api/auth/logout"
RESEND = "/api/auth/resend-confirmation"
OTP_SEND = "/api/auth/otp/send"
OTP_VERIFY = "/api/auth/otp/verify"

QA_PASSWORD = "T2bQaPassw0rd"

USER_KEYS = {"id", "fullName", "email", "phone", "college", "addresses", "isStudentVerified"}
ADDRESS_KEYS = {
    "id", "label", "fullName", "phone", "line1", "city", "state", "pincode", "isDefault",
}


def qa_email(domain: str = "iitp.ac.in") -> str:
    """Unique QA-namespace email; the prefix scopes the session cleanup sweeps."""
    return f"{QA_EMAIL_PREFIX}{secrets.token_hex(5)}@{domain}"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------- registry ----

def track_user(registry: dict, email: str, auth_id: str | None) -> None:
    registry["users"][email] = auth_id


def track_registered_user(service, registry: dict, email: str) -> None:
    """Track via the profiles row (profiles.id == auth.users.id). Falls back to
    the email-based sweep when no profile exists (compensating-delete cases)."""
    rows = (
        service.table("profiles")
        .select("id")
        .eq("email", email)
        .limit(1)
        .execute()
        .data
    )
    track_user(registry, email, rows[0]["id"] if rows else None)


def track_otp_row(registry: dict, row_id: str) -> None:
    registry["otp_row_ids"].append(row_id)


# ------------------------------------------------------------ DB factories ----

def pick_category_slugs(service, n: int = 2) -> list[str]:
    """Real seeded category slugs (never hardcode them here)."""
    rows = (
        service.table("categories")
        .select("slug")
        .order("slug")
        .limit(n)
        .execute()
        .data
    )
    assert rows, "categories table must be seeded"
    return [row["slug"] for row in rows]


def insert_otp_row(service, phone: str, *, minutes: int = 10) -> str:
    """Direct otp_codes insert — for phones the API refuses to serve (e.g.
    already-registered ones, 409) or when only the token matters. Returns the
    row id (which doubles as the verify_token jti)."""
    row = (
        service.table("otp_codes")
        .insert({
            "phone": phone,
            "code_hash": hash_otp("000000"),
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(),
        })
        .execute()
        .data[0]
    )
    return row["id"]


def craft_verify_token(phone: str, jti: str, *, expired: bool = False,
                       purpose: str = TOKEN_PURPOSE, secret: str | None = None) -> str:
    """Mint a verify-shaped HS256 JWT straight from settings (real APP_SECRET
    by default, read in-process — never printed)."""
    now = datetime.now(timezone.utc)
    exp = now - timedelta(seconds=120) if expired else now + timedelta(minutes=OTP_TTL_MINUTES)
    payload = {
        "phone": phone,
        "purpose": purpose,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, secret if secret is not None else get_settings().app_secret,
                      algorithm=TOKEN_ALGORITHM)


# ------------------------------------------------------------------ flows ----

def request_verify_token(client, phone: str) -> str:
    """Real otp/send -> otp/verify round trip (MOCK_OTP=true surfaces devOtp)."""
    r = client.post(OTP_SEND, json={"phone": phone})
    assert r.status_code == 200, f"otp/send -> {r.status_code}"
    dev = r.json().get("devOtp")
    assert dev, "MOCK_OTP=true must surface devOtp for the QA flow"
    r = client.post(OTP_VERIFY, json={"phone": phone, "code": dev})
    assert r.status_code == 200, f"otp/verify -> {r.status_code}"
    return r.json()["verifyToken"]


def register_payload(phone: str, verify_token: str, category_slugs: list[str], *,
                     email: str | None = None, password: str = QA_PASSWORD,
                     full_name: str = "QA T2b User", college: str | None = "QA College") -> dict:
    """camelCase register body per specs/03. college=None omits the key."""
    body = {
        "fullName": full_name,
        "email": email if email is not None else qa_email(),
        "password": password,
        "phone": phone,
        "verifyToken": verify_token,
        "categorySlugs": list(category_slugs),
    }
    if college is not None:
        body["college"] = college
    return body


def patch_auto_confirm(monkeypatch) -> None:
    """demo_auto_confirm=True -> register uses the admin API path (no email)."""
    monkeypatch.setattr(get_settings(), "demo_auto_confirm", True)


def register_confirmed_user(client, service, registry: dict, fresh_phone, monkeypatch, *,
                            domain: str = "iitp.ac.in") -> dict:
    """OTP round trip + register on the admin path. Returns {"email","phone"}."""
    patch_auto_confirm(monkeypatch)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email(domain)
    resp = client.post(REGISTER, json=register_payload(
        email=email, phone=phone, verify_token=token,
        category_slugs=pick_category_slugs(service)))
    assert resp.status_code == 200, f"register -> {resp.status_code}"
    track_registered_user(service, registry, email)
    return {"email": email, "phone": phone}


def login_tokens(client, email: str, password: str = QA_PASSWORD) -> dict:
    r = client.post(LOGIN, json={"email": email, "password": password})
    assert r.status_code == 200, f"login -> {r.status_code}"
    return r.json()


def make_qa_user(service, registry: dict, fresh_phone, *, confirmed: bool = True,
                 domain: str = "iitp.ac.in", with_profile: bool = True) -> dict:
    """Admin-create an auth user (no email involved) + optional profile row.
    The direct analogue of the demo_auto_confirm register path for session tests."""
    email = qa_email(domain)
    phone = fresh_phone()
    res = service.auth.admin.create_user({
        "email": email,
        "password": QA_PASSWORD,
        "email_confirm": confirmed,
        "user_metadata": {"full_name": "QA Session User"},
    })
    user = getattr(res, "user", res)
    auth_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    track_user(registry, email, auth_id)
    if with_profile and auth_id:
        service.table("profiles").insert({
            "id": auth_id,
            "full_name": "QA Session User",
            "email": email,
            "phone": phone,
            "college": "QA College",
            "category_picks": [],
            "student_email_confirmed_at": (
                datetime.now(timezone.utc).isoformat() if confirmed else None
            ),
        }).execute()
    return {"id": auth_id, "email": email, "phone": phone}
