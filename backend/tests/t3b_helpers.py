"""Shared helpers for the T3b (profile + addresses) adversarial tests.

Additive to the T2a/T2b/T3a suites — no existing test file or production code
is touched.

Secrets discipline: tokens minted here (logins) are used in-process only and
never printed; assertion messages carry status codes, ids, labels and shapes —
never auth bodies or any .env value.

Cleanup model (the suite must be re-run green, and a crashed earlier run must
not poison the next one):
- ``aarav_profile_guard``  — SELF-HEALS aarav's profile fields to the seed
  values at setup and unconditionally restores them at teardown, so a mid-test
  crash can never leave ``full_name``/``college``/``category_picks`` mutated.
  Only those three columns are ever written (phone/student_email_confirmed_at
  are immutable via the API and are never touched by these tests).
- ``address_tracker``      — pre-sweeps orphaned "QA T3b" labelled addresses
  for the seeded demo users (crashed-run leftovers) and re-asserts the
  one-default invariant, then deletes every address id a test registers.
- QA users created for the first-address-rule test live in the t2b-qa-
  namespace and are admin-deleted by the session ``qa_registry`` (FK cascades
  remove profile + addresses).
- Seeded rows are NEVER deleted or destructively modified.
"""

import pytest
from supabase import Client

from t3a_helpers import AARAV_EMAIL, PRIYA_EMAIL

# ------------------------------------------------------------ endpoints ----

PROFILE = "/api/profile"
PROFILE_CATEGORIES = "/api/profile/categories"
ADDRESSES = "/api/addresses"


def address_url(address_id: str) -> str:
    return f"/api/addresses/{address_id}"


def default_url(address_id: str) -> str:
    return f"/api/addresses/{address_id}/default"


# ------------------------------------------------------- seed ground truth ----
# Exact seeded values (seed.py) that aarav's profile must be restored to.
AARAV_SEED_FULL_NAME = "Aarav Sharma"
AARAV_SEED_COLLEGE = "IIT Patna"
AARAV_SEED_PICKS = ["notebooks", "pens-pencils", "exam-essentials"]
AARAV_SEED_PHONE = "9876543210"
AARAV_SEED_ADDRESS_LABELS = {"Hostel", "Home"}

QA_ADDRESS_LABEL_PREFIX = "QA T3b"


def profile_id_by_email(service: Client, email: str) -> str:
    rows = (
        service.table("profiles")
        .select("id")
        .eq("email", email)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"seeded profile for {email} must exist"
    return rows[0]["id"]


def profile_fields(service: Client, user_id: str) -> dict:
    rows = (
        service.table("profiles")
        .select("id,full_name,email,phone,college,category_picks")
        .eq("id", user_id)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"profile {user_id} must exist"
    return rows[0]


def db_addresses(service: Client, user_id: str) -> list[dict]:
    return (
        service.table("addresses")
        .select("*")
        .eq("user_id", user_id)
        .order("id")
        .execute()
        .data
    )


def qa_address_payload(**overrides) -> dict:
    """Valid camelCase AddressCreateRequest body; override any field per test."""
    payload = {
        "label": f"{QA_ADDRESS_LABEL_PREFIX} Dorm",
        "fullName": "Aarav Sharma",
        "phone": "9876543210",
        "line1": "QA Block 9, Test Campus Road",
        "city": "Pune",
        "state": "Maharashtra",
        "pincode": "411007",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------- fixtures ----

@pytest.fixture
def aarav_profile_guard(service: Client) -> str:
    """Yields aarav's profile id; guarantees his profile fields are EXACTLY the
    seed values before AND after the test (self-heal + unconditional restore).
    Only full_name / college / category_picks are written — never phone or the
    student stamp (FR-22: phone is immutable and these tests never touch it)."""

    def _restore() -> None:
        service.table("profiles").update({
            "full_name": AARAV_SEED_FULL_NAME,
            "college": AARAV_SEED_COLLEGE,
            "category_picks": list(AARAV_SEED_PICKS),
        }).eq("id", profile_id_by_email(service, AARAV_EMAIL)).execute()

    _restore()  # self-heal: a crashed earlier run must not poison assertions
    yield profile_id_by_email(service, AARAV_EMAIL)
    _restore()  # teardown runs even when the test fails


@pytest.fixture
def address_tracker(service: Client) -> list[str]:
    """Pre-sweeps crashed-run orphans for the seeded demo users, then tracks
    address ids created by a test; every tracked id is deleted at teardown so
    aarav always ends with exactly his 2 seeded addresses and priya with hers."""
    try:  # best-effort pre-sweep — must never break collection
        for email in (AARAV_EMAIL, PRIYA_EMAIL):
            uid = profile_id_by_email(service, email)
            (
                service.table("addresses")
                .delete()
                .eq("user_id", uid)
                .like("label", f"{QA_ADDRESS_LABEL_PREFIX}%")
                .execute()
            )
        rows = db_addresses(service, profile_id_by_email(service, AARAV_EMAIL))
        if rows and not any(r["is_default"] for r in rows):
            # restore the one-default invariant the seed guarantees
            fallback = next(
                (r for r in rows if r["label"] == "Hostel"), rows[0]
            )
            (
                service.table("addresses")
                .update({"is_default": True})
                .eq("id", fallback["id"])
                .execute()
            )
    except Exception:
        pass

    created: list[str] = []
    yield created
    for address_id in created:
        try:
            service.table("addresses").delete().eq("id", address_id).execute()
        except Exception:
            # Teardown must never mask a test result.
            pass


@pytest.fixture
def priya_id(service: Client) -> str:
    return profile_id_by_email(service, PRIYA_EMAIL)
