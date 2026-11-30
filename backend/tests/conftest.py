"""Shared fixtures for the CampusCart backend adversarial QA suite (T2a).

- Puts the backend dir on sys.path so ``import app.*`` works whether pytest
  is run from the repo root (``python -m pytest backend/tests``) or from
  ``backend/`` itself.
- ``client``  — in-process fastapi.testclient.TestClient(app.main.app); the
  optional dev server on :8000 is never touched.
- ``service`` — Supabase service-role client (bypasses RLS), used ONLY for
  DB assertions and cleanup, never for Supabase auth calls (specs ground
  rules).
- ``used_phones`` / ``fresh_phone`` — random unused 10-digit Indian numbers
  with prefix 97; every ``otp_codes`` row a test creates for its phones is
  deleted in teardown so re-runs stay green.

Secrets: backend/.env is loaded implicitly by app.core.config. No fixture or
test in this suite ever prints, logs, or echoes a secret value (keys, JWTs,
APP_SECRET).
"""

import secrets
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from supabase import Client, create_client  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def service() -> Client:
    """Service-role Supabase client for DB assertions and cleanup only."""
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_service_role_key)


@pytest.fixture
def client() -> TestClient:
    """In-process TestClient over the real FastAPI app (no network server)."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def used_phones(service: Client) -> list[str]:
    """Phones a test touched; all their otp_codes rows are deleted after."""
    phones: list[str] = []
    yield phones
    for phone in phones:
        try:
            service.table("otp_codes").delete().eq("phone", phone).execute()
        except Exception:
            # Teardown must never mask a test result; leftover rows belong to
            # random numbers that cannot collide with future runs.
            pass


@pytest.fixture
def fresh_phone(used_phones: list[str], service: Client):
    """Factory for unused 10-digit Indian numbers, prefix 97 (FR-1)."""

    def _fresh() -> str:
        while True:
            phone = "97" + "".join(secrets.choice("0123456789") for _ in range(8))
            if phone in used_phones:
                continue
            existing = (
                service.table("otp_codes")
                .select("id")
                .eq("phone", phone)
                .limit(1)
                .execute()
                .data
            )
            if not existing:
                used_phones.append(phone)
                return phone

    return _fresh


# ---------------------------------------------------------------------------
# T2b add-ons (additive only — the T2a fixtures above are untouched).
#
# Register/session tests create REAL auth users. All of them live in a
# dedicated "t2b-qa-" email namespace so the cleanup sweeps below can never
# match a seeded account. Secrets discipline unchanged: nothing here prints
# tokens, keys, or any other .env value.
# ---------------------------------------------------------------------------

QA_EMAIL_PREFIX = "t2b-qa-"


def _admin_user_id(user) -> str | None:
    """Auth id from either the SDK object or a plain dict shape."""
    uid = getattr(user, "id", None)
    if uid:
        return uid
    return user.get("id") if isinstance(user, dict) else None


@pytest.fixture(scope="session")
def qa_registry(service: Client):
    """Tracks every auth user + directly-inserted otp_codes row created by the
    T2b tests, and sweeps them at session end so re-runs stay green.

    - Setup: deletes leftover auth users whose email starts with the QA prefix
      (orphans from a crashed earlier run). Seeded users never match.
    - Teardown: admin-deletes every tracked auth user (FK cascades remove the
      profile + addresses, schema.sql) and deletes tracked otp_codes rows by
      id. Best-effort only — teardown never asserts, never masks a result.
    """
    from app.services.profile import find_auth_user_by_email

    users: dict[str, str | None] = {}  # email -> auth id (None when unknown)
    otp_row_ids: list[str] = []

    def _delete_user(uid: str) -> None:
        try:
            service.auth.admin.delete_user(uid)
        except Exception:
            pass

    try:  # pre-sweep: orphans of a crashed previous run, prefix-scoped only
        page = 1
        while True:
            resp = service.auth.admin.list_users(page=page, per_page=200)
            batch = getattr(resp, "users", resp) or []
            for user in batch:
                email = getattr(user, "email", None) or (
                    user.get("email") if isinstance(user, dict) else ""
                )
                if str(email or "").lower().startswith(QA_EMAIL_PREFIX):
                    uid = _admin_user_id(user)
                    if uid:
                        _delete_user(uid)
            if len(batch) < 200:
                break
            page += 1
    except Exception:
        pass

    yield {"users": users, "otp_row_ids": otp_row_ids}

    for email, uid in list(users.items()):
        target = uid
        if target is None:  # e.g. register failed mid-way; find by email
            try:
                found = find_auth_user_by_email(email)
            except Exception:
                found = None
            target = _admin_user_id(found) if found is not None else None
        if target:
            _delete_user(target)
    for row_id in otp_row_ids:
        try:
            service.table("otp_codes").delete().eq("id", row_id).execute()
        except Exception:
            pass
