"""Shared helpers for the T4 (sell + uploads) adversarial tests.

Additive to the T2a/T2b/T3 suites — no existing test file or production code
is touched.

Secrets discipline: seeded credentials below are the public demo values from
seed.py/README; tokens are used in-process and never printed; assertion
messages carry status codes and payload shapes only.

Cleanup model (task contract "everything cleaned up"):
- Every listing created through the API is registered in the ``qa_listings``
  tracker and hard-deleted from the products table at teardown (service
  client, RLS bypass) — even when the test fails mid-way.
- Every uploaded object's storage path (the segment after
  ``/product-images/`` in its public URL) is registered in ``qa_uploads`` and
  removed via ``storage.from_('product-images').remove([...])`` at teardown.
- Seeded products are never mutated — non-owner probes only ever receive 403s,
  and the module keeps a popularity/count snapshot to prove the 28 seeded rows
  are byte-identical after the whole file runs.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from supabase import Client

from t3a_helpers import FEED, PRODUCTS, PRODUCT_KEYS, SNAKE_CASE_FORBIDDEN, bearer

__all__ = [  # keep import * clean; everything else is explicit
    "MY_LISTINGS",
    "UPLOADS",
    "STORAGE_BUCKET",
    "assert_listing_shape",
    "create_listing",
    "db_product",
    "feed_product_ids",
    "listing_url",
    "products_total",
    "qa_listing_payload",
    "search_products",
    "storage_path_from_url",
    "unique_listing_name",
]

MY_LISTINGS = "/api/my/listings"
UPLOADS = "/api/uploads/image"
STORAGE_BUCKET = "product-images"

# Storage paths are "{user_id}/<random>.<ext>" — good enough to assert layout
# without leaking anything (user ids are not secrets, but we only check shape).
LISTING_NAME_PREFIX = "QA T4"


# ------------------------------------------------------------------ payloads ----

def unique_listing_name() -> str:
    """Collision-proof listing name; doubles as an exact q-search token."""
    return f"{LISTING_NAME_PREFIX} {uuid.uuid4().hex[:12]}"


def qa_listing_payload(category: str, **overrides) -> dict:
    """Canonical camelCase Sell-form payload (frontend contract, specs/03)."""
    payload = {
        "name": unique_listing_name(),
        "description": "QA T4 adversarial listing — safe to delete",
        "categorySlug": category,
        "price": 49.5,
        "stock": 3,
        "image": "",
    }
    payload.update(overrides)
    return payload


def create_listing(client: TestClient, token: str, tracker: list,
                   category: str, **overrides) -> dict:
    """POST /api/products as ``token``; registers the id for teardown."""
    resp = client.post(
        PRODUCTS,
        json=qa_listing_payload(category, **overrides),
        headers=bearer(token),
    )
    assert resp.status_code == 200, (
        f"listing create -> {resp.status_code}: {resp.json()}"
    )
    body = resp.json()
    tracker.append(body["id"])
    return body


# ------------------------------------------------------------------- lookups ----

def listing_url(product_id: str) -> str:
    return f"{PRODUCTS}/{product_id}"


def search_products(client: TestClient, name: str) -> dict:
    """GET /api/products?q=<name> — the q tokens all live in the name."""
    resp = client.get(PRODUCTS, params={"q": name, "limit": 10})
    assert resp.status_code == 200, f"products search -> {resp.status_code}"
    return resp.json()


def products_total(client: TestClient) -> int:
    resp = client.get(PRODUCTS, params={"limit": 1})
    assert resp.status_code == 200, f"products total probe -> {resp.status_code}"
    return resp.json()["total"]


def feed_product_ids(client: TestClient, token: str | None = None) -> list[str]:
    """FR-10 feed at limit=100 — every in-stock, not-sold listing fits the
    page (28 seeded + QA rows), so membership is category-independent."""
    headers = bearer(token) if token else {}
    resp = client.get(FEED, params={"limit": 100}, headers=headers)
    assert resp.status_code == 200, f"feed -> {resp.status_code}"
    return [item["id"] for item in resp.json()]


def db_product(service: Client, product_id: str) -> dict | None:
    rows = (
        service.table("products")
        .select("*")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def storage_path_from_url(url: str) -> str:
    """Path segment after ``/product-images/`` — what storage.remove expects."""
    marker = f"/{STORAGE_BUCKET}/"
    assert marker in url, f"upload url does not point at {STORAGE_BUCKET}: shape only"
    return url.split(marker, 1)[1]


# --------------------------------------------------------------- assertions ----

def assert_listing_shape(item: dict, *, discounted: bool) -> None:
    """ListingOut = frontend Product + optional discountedPrice + viewCount
    (camelCase only; viewCount is the sanctioned Stretch addition)."""
    allowed = PRODUCT_KEYS | ({"discountedPrice"} if discounted else set()) | {"viewCount"}
    unexpected = set(item) - allowed
    assert not unexpected, (
        f"unexpected extra keys in listing payload: {sorted(unexpected)}"
    )
    leaked = set(item) & SNAKE_CASE_FORBIDDEN
    assert not leaked, f"snake_case keys leaked into payload: {sorted(leaked)}"
    assert ("discountedPrice" in item) == discounted, (
        f"discountedPrice presence mismatch (expected present={discounted}, "
        f"keys={sorted(item)})"
    )
    assert isinstance(item.get("viewCount"), int) and item["viewCount"] >= 0, (
        f"viewCount must be a non-negative int, got {item.get('viewCount')!r}"
    )


# ------------------------------------------------------------------ fixtures ----

@pytest.fixture
def qa_listings(service: Client) -> list[str]:
    """Tracker for every product id a test creates; hard-deleted at teardown."""
    created: list[str] = []
    yield created
    for pid in created:
        try:
            service.table("products").delete().eq("id", pid).execute()
        except Exception:
            # Teardown must never mask a test result.
            pass


@pytest.fixture
def qa_uploads(service: Client) -> list[str]:
    """Tracker for uploaded storage paths; removed from the bucket at teardown."""
    paths: list[str] = []
    yield paths
    storage = service.storage.from_(STORAGE_BUCKET)
    for path in paths:
        try:
            storage.remove([path])
        except Exception:
            pass


@pytest.fixture(scope="module")
def sell_category(service: Client) -> str:
    """A real seeded category slug, fetched live (never hardcoded)."""
    rows = (
        service.table("categories")
        .select("slug")
        .order("slug")
        .execute()
        .data
    )
    assert rows, "seeded categories must exist"
    return rows[0]["slug"]


@pytest.fixture(scope="module")
def seeded_snapshot(service: Client) -> dict:
    """Baseline of the 28 seeded products for the end-of-module pristine check."""
    rows = service.table("products").select("id,popularity").execute().data
    return {
        "count": len(rows),
        "popularity": {row["id"]: row["popularity"] for row in rows},
    }
