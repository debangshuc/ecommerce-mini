"""Shared helpers for the T3a (catalog/feed) adversarial tests.

Additive to the T2a/T2b suites — no existing test file or production code is
touched.

Secrets discipline: tokens minted here (logins, forged JWTs) are used
in-process only and never printed; assertion messages carry status codes and
payload shapes, never auth bodies or any .env value.

Cleanup model:
- DB assertions/cleanup go through the session ``service`` client (RLS bypass).
- Seeded products are only ever TEMPORARILY mutated (stock/popularity); every
  mutation path restores the original value in a ``finally`` block.
- product_views rows created by tests are deleted again; aarav's view history
  may be wiped wholesale in the personalization test (explicitly sanctioned —
  demo account, views rebuild naturally).
"""

from decimal import ROUND_HALF_UP, Decimal

import jwt
import pytest
from fastapi.testclient import TestClient
from supabase import Client

from app.core.config import get_settings
from app.main import app
from t2b_helpers import LOGIN

# Seeded demo credentials (public values from seed.py/README — not secrets).
AARAV_EMAIL = "aarav.sharma@iitp.ac.in"
PRIYA_EMAIL = "priya.patel@gmail.com"
SEEDED_PASSWORD = "Password1"

CATEGORIES = "/api/categories"
PRODUCTS = "/api/products"
FEED = "/api/feed/products"

GARBAGE_BEARER = "Bearer garbage.token.here"
EMPTY_BEARER = "Bearer "


def detail_url(product_id: str) -> str:
    return f"/api/products/{product_id}"


def similar_url(product_id: str) -> str:
    return f"/api/products/{product_id}/similar"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------- payload contracts ----

CATEGORY_KEYS = {"id", "name", "slug", "description", "image", "accent"}

# frontend `Product` shape (specs/03 — frontend types are the contract);
# discountedPrice is the optional verified-student-only addition (FR-8);
# isSold is the additive mark-sold field (specs/03 amendment, 2026-11-30).
PRODUCT_KEYS = {
    "id", "name", "description", "price", "category", "image", "images",
    "stock", "rating", "reviewCount", "popularity", "brand", "tags", "isSold",
}
SNAKE_CASE_FORBIDDEN = {
    "discounted_price", "review_count", "category_slug", "is_sold",
    "seller_id", "created_at", "view_count",
}


def expected_discounted_price(price) -> float:
    """FR-8/FR-9 money math: Decimal(str(price)) x (1 - pct/100), ROUND_HALF_UP.

    With the configured STUDENT_DISCOUNT_PERCENT=10 this is exactly the
    prescribed ``Decimal(price) * Decimal('0.9')`` ROUND_HALF_UP rounding.
    """
    pct = Decimal(get_settings().student_discount_percent)
    factor = Decimal(1) - pct / Decimal(100)
    return float((Decimal(str(price)) * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def assert_product_shape(item: dict, *, discounted: bool) -> None:
    """Frontend Product contract: only camelCase keys, discountedPrice exactly
    when the requester is student-verified (FR-8), no snake_case leakage."""
    allowed = PRODUCT_KEYS | ({"discountedPrice"} if discounted else set())
    unexpected = set(item) - allowed
    assert not unexpected, f"unexpected extra keys in product payload: {sorted(unexpected)}"
    leaked = set(item) & SNAKE_CASE_FORBIDDEN
    assert not leaked, f"snake_case keys leaked into payload: {sorted(leaked)}"
    assert ("discountedPrice" in item) == discounted, (
        f"discountedPrice presence mismatch (expected present={discounted}, "
        f"keys={sorted(item)})"
    )
    if discounted:
        assert isinstance(item["discountedPrice"], (int, float))
        assert item["discountedPrice"] <= item["price"], (
            f"discountedPrice {item['discountedPrice']} must not exceed price {item['price']}"
        )


# ------------------------------------------------------------------ fixtures ----

@pytest.fixture
def aarav_token(client) -> str:
    """Seeded demo login — allowlisted .ac.in + confirmed => student-verified."""
    resp = client.post(LOGIN, json={"email": AARAV_EMAIL, "password": SEEDED_PASSWORD})
    assert resp.status_code == 200, f"seeded login (aarav) -> {resp.status_code}"
    return resp.json()["accessToken"]


@pytest.fixture
def priya_token(client) -> str:
    """Seeded demo login — confirmed but NON-allowlisted => not student-verified."""
    resp = client.post(LOGIN, json={"email": PRIYA_EMAIL, "password": SEEDED_PASSWORD})
    assert resp.status_code == 200, f"seeded login (priya) -> {resp.status_code}"
    return resp.json()["accessToken"]


@pytest.fixture
def aarav_id(service: Client) -> str:
    return service_profile(service, AARAV_EMAIL)["id"]


@pytest.fixture
def bad_auth_headers(aarav_id: str) -> list[str]:
    """Optional-auth abuse: garbage token, empty bearer, expired-but-valid-format
    Supabase-style JWT signed with the real APP_SECRET. Values are never printed."""
    return [
        GARBAGE_BEARER,
        EMPTY_BEARER,
        f"Bearer {_expired_supabase_style_token(aarav_id)}",
    ]


@pytest.fixture
def view_target(service: Client) -> dict:
    """Stable seeded product used for view-tracking tests (never mutated)."""
    return product_by_name(service, "Classmate Ruled Notebook 200 Pages")


@pytest.fixture
def lenient_client():
    """TestClient that turns server-side exceptions into 500 responses instead
    of re-raising — used by the malformed-identifier tests."""
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# -------------------------------------------------------------------- helpers ----

def service_profile(service: Client, email: str) -> dict:
    rows = (
        service.table("profiles")
        .select("id,email,category_picks,student_email_confirmed_at")
        .eq("email", email)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"seeded profile for {email} must exist"
    return rows[0]


def product_by_name(service: Client, name: str) -> dict:
    rows = (
        service.table("products")
        .select("*")
        .eq("name", name)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"seeded product {name!r} must exist"
    return rows[0]


def db_instock_ids(service: Client) -> set[str]:
    """Products a shop grid/feed may legally show (FR-16: not sold, stock > 0)."""
    rows = (
        service.table("products")
        .select("id")
        .eq("is_sold", False)
        .gt("stock", 0)
        .execute()
        .data
    )
    return {row["id"] for row in rows}


def db_seller_product_ids(service: Client, seller_id: str) -> set[str]:
    rows = service.table("products").select("id").eq("seller_id", seller_id).execute().data
    return {row["id"] for row in rows}


def view_ids(service: Client, user_id: str, product_id: str) -> set[str]:
    rows = (
        service.table("product_views")
        .select("id")
        .eq("user_id", user_id)
        .eq("product_id", product_id)
        .execute()
        .data
    )
    return {row["id"] for row in rows}


def delete_view_rows(service: Client, row_ids: set[str]) -> None:
    for row_id in row_ids:
        service.table("product_views").delete().eq("id", row_id).execute()


def popularity_of(service: Client, product_id: str) -> int:
    rows = (
        service.table("products")
        .select("popularity")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"product {product_id} must exist"
    return rows[0]["popularity"] or 0


def set_popularity(service: Client, product_id: str, value: int) -> None:
    service.table("products").update({"popularity": value}).eq("id", product_id).execute()


def _expired_supabase_style_token(sub: str) -> str:
    """Expired-but-well-formed Supabase-shaped access JWT (HS256, real
    APP_SECRET, exp in the past). Verification goes through Supabase
    get_user, so this must simply behave anonymous — never a 401."""
    import time

    now = int(time.time())
    payload = {
        "aud": "authenticated",
        "role": "authenticated",
        "sub": sub,
        "email": AARAV_EMAIL,
        "iat": now - 7200,
        "exp": now - 3600,
    }
    return jwt.encode(payload, get_settings().app_secret, algorithm="HS256")
