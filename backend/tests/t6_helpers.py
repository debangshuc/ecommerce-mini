"""Shared helpers for the T6 (reviews API) adversarial tests.

Additive to the T2a–T5 suites — no existing test file or production code is
touched.

Secrets discipline: seeded credentials are the public demo values from
seed.py (via t3a_helpers); tokens are used in-process and never printed;
assertion messages carry status codes, ids and shapes only — never auth
bodies or any .env value.

Cleanup model (task contract "every row cleaned up, seeded rating/reviewCount
restored exactly, re-runs green"):
- ``qa_reviews``  — per-test tracker for every review row a test creates (via
  the API or a direct service-client insert); rows are hard-deleted at
  teardown and ``recompute_product_rating`` is re-run for every product the
  test touched, so the seeded products' rating/review_count return to the
  values implied by the remaining rows (FR-21 maintenance, done by us when we
  remove our own rows).
- ``t6_pristine`` — module-scoped snapshot of rating/review_count for the
  seeded products this module exercises, taken AFTER a presweep of crashed-run
  leftovers; the final test proves the stored values are byte-identical to the
  snapshot AND equal to the recomputed truth from the reviews table.
- ``presweep_t6_leftovers`` — crash tolerance (delete-then-assert): removes
  orphaned "QA T6" listings + their orders/order_items/reviews and the exact
  demo-user review pairs this module creates on seeded products, then
  recomputes those products' ratings. Scoped to THIS module's namespace only —
  seeded rows and other suites' rows are never touched.
- Orders created in-test go through the T5 ``qa_orders`` tracker (stock +
  popularity snapshot/restore, order + order_items deletion); QA listings go
  through the T4 ``qa_listings`` tracker, created under the dedicated
  "QA T6" name prefix so presweep can find orphans.
"""

from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal

import pytest
from fastapi.testclient import TestClient
from supabase import Client

from t3a_helpers import AARAV_EMAIL, PRIYA_EMAIL, bearer, product_by_name

# ------------------------------------------------------------- constants ----

LISTING_NAME_PREFIX = "QA T6"  # presweep namespace — keep in sync with the tests


def review_url(product_id: str) -> str:
    return f"/api/products/{product_id}/reviews"


# Exact frontend review item shape (specs/03 Reviews section).
REVIEW_LIST_KEYS = {"items"}
REVIEW_ITEM_KEYS = {"id", "userName", "rating", "comment", "createdAt"}
REVIEW_SNAKE_FORBIDDEN = {
    "user_name", "created_at", "product_id", "user_id", "full_name",
}

MAX_COMMENT_LENGTH = 1000  # app/services/reviews.py MAX_COMMENT_LENGTH

# Seeded products this module exercises (owners per seed.py's seller rotation;
# asserted live via owned_product in the tests — never trusted blindly).
CALCULATOR = "Casio FX-82MS Scientific Calculator"      # aarav-owned; aarav Delivered (1x)
PENCILS = "Apsara Platinum Pencils - Pack of 10"        # rohan-owned; aarav Delivered (2x)
PROCESSING_KIT = "Fresher Engineering Stationery Kit"   # aarav-owned; aarav Processing only
DESK_ORGANISER = "Mesh Desk Organiser"                  # priya-owned; aarav never ordered

PRISTINE_PRODUCT_NAMES = [CALCULATOR, PENCILS, PROCESSING_KIT, DESK_ORGANISER]

# The demo-user review pairs this module may create on seeded products —
# the exact scope of the crash-leftover presweep (never deletes others' rows).
SEEDED_SWEEP_PAIRS = [
    (CALCULATOR, [AARAV_EMAIL]),
    (PENCILS, [AARAV_EMAIL, PRIYA_EMAIL]),
    (PROCESSING_KIT, [AARAV_EMAIL]),
    (DESK_ORGANISER, [AARAV_EMAIL, PRIYA_EMAIL]),
]


# --------------------------------------------------------------- payloads ----

def review_payload(rating, comment=None, *, omit_comment: bool = False) -> dict:
    """camelCase POST body. By default ``comment`` is sent explicitly (null
    included); ``omit_comment=True`` drops the key entirely to prove both
    spellings store NULL."""
    body = {"rating": rating}
    if not omit_comment:
        body["comment"] = comment
    return body


def unique_qa_listing_name() -> str:
    """Collision-proof listing name under the QA T6 presweep namespace."""
    return f"{LISTING_NAME_PREFIX} {uuid.uuid4().hex[:12]}"


def create_qa_listing(client: TestClient, token: str, tracker: list,
                      category: str, **overrides) -> dict:
    """T4 create_listing, but the name is forced into the QA T6 namespace so
    crashed-run orphans are findable by the presweep."""
    overrides.setdefault("name", unique_qa_listing_name())
    from t4_helpers import create_listing  # local import: no cycle at module load

    return create_listing(client, token, tracker, category, **overrides)


# ---------------------------------------------------------- shape assertions ----

def assert_review_shape(item: dict) -> None:
    """specs/03 review item contract: exactly {id, userName, rating, comment,
    createdAt} — no extra keys, no snake_case leakage, sane field types."""
    unexpected = set(item) - REVIEW_ITEM_KEYS
    assert not unexpected, (
        f"unexpected extra keys in review item: {sorted(unexpected)}"
    )
    missing = REVIEW_ITEM_KEYS - set(item)
    assert not missing, f"review item is missing keys: {sorted(missing)}"
    leaked = set(item) & REVIEW_SNAKE_FORBIDDEN
    assert not leaked, f"snake_case keys leaked into review item: {sorted(leaked)}"
    assert isinstance(item["id"], str) and item["id"]
    assert type(item["rating"]) is int and 1 <= item["rating"] <= 5, (
        f"rating must be an int 1-5 (bool excluded), got {item['rating']!r}"
    )
    assert item["comment"] is None or isinstance(item["comment"], str)
    assert isinstance(item["userName"], str) and item["userName"]
    from datetime import datetime

    datetime.fromisoformat(item["createdAt"])  # parseable timestamp


# ------------------------------------------------------------ DB helpers ----

def recompute_rating(service: Client, product_id: str) -> None:
    """Re-run the FR-21 RPC via the service client (service_role EXECUTE)."""
    service.rpc(
        "recompute_product_rating", {"p_product_id": product_id}
    ).execute()


def stored_rating_row(service: Client, product_id: str) -> dict:
    """Current products.rating / review_count for a product (numeric + int)."""
    rows = (
        service.table("products")
        .select("id,rating,review_count")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"product {product_id} must exist"
    return {"rating": rows[0]["rating"], "review_count": rows[0]["review_count"]}


def db_review_rows(service: Client, product_id: str,
                   user_id: str | None = None) -> list[dict]:
    query = service.table("reviews").select("id,rating,comment,user_id")
    query = query.eq("product_id", product_id)
    if user_id is not None:
        query = query.eq("user_id", user_id)
    return query.execute().data


def expected_rating_from_table(service: Client, product_id: str) -> tuple[Decimal, int]:
    """Independent FR-21 recomputation from the reviews table: the rating and
    review_count the product row MUST carry. Mirrors the RPC's
    ROUND(AVG(rating)::numeric, 1) — Decimal + ROUND_HALF_UP, never round()."""
    rows = service.table("reviews").select("rating").eq("product_id", product_id).execute().data
    if not rows:
        return Decimal("0.0"), 0
    total = sum(Decimal(row["rating"]) for row in rows)
    avg = (total / Decimal(len(rows))).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    return avg, len(rows)


def assert_rating_recomputed(service: Client, product_id: str,
                             *, min_reviews: int = 1) -> None:
    """FR-21 assertion: the stored product row matches the recomputed truth."""
    avg, count = expected_rating_from_table(service, product_id)
    assert count >= min_reviews, (
        f"premise: expected >= {min_reviews} review(s) on the product, table has {count}"
    )
    stored = stored_rating_row(service, product_id)
    assert Decimal(str(stored["rating"])) == avg, (
        f"FR-21: products.rating {stored['rating']!r} != recomputed ROUND(avg,1) {avg}"
    )
    assert stored["review_count"] == count, (
        f"FR-21: products.review_count {stored['review_count']!r} != review rows {count}"
    )


def order_statuses_for_product(service: Client, buyer_id: str,
                               product_id: str) -> list[str]:
    """Statuses of ``buyer_id``'s orders that contain ``product_id`` — the
    verified-purchase premise check. NOTE: the orders buyer column is
    buyer_id (schema.sql), NOT user_id."""
    items = (
        service.table("order_items")
        .select("order_id")
        .eq("product_id", product_id)
        .execute()
        .data
    )
    if not items:
        return []
    rows = (
        service.table("orders")
        .select("id,status")
        .in_("id", [row["order_id"] for row in items])
        .eq("buyer_id", buyer_id)
        .execute()
        .data
    )
    return [row["status"] for row in rows]


def delivered_order_ids_with_product(service: Client, buyer_id: str,
                                     product_id: str) -> list[str]:
    """FR-20 verified purchases: ids of the buyer's Delivered orders containing
    the product (only these make a user a legitimate reviewer)."""
    items = (
        service.table("order_items")
        .select("order_id")
        .eq("product_id", product_id)
        .execute()
        .data
    )
    if not items:
        return []
    rows = (
        service.table("orders")
        .select("id,status")
        .in_("id", [row["order_id"] for row in items])
        .eq("buyer_id", buyer_id)
        .execute()
        .data
    )
    return [row["id"] for row in rows if row["status"] == "Delivered"]


# -------------------------------------------------------------- presweep ----

def presweep_t6_leftovers(service: Client) -> None:
    """Delete-then-assert tolerance for crashed earlier runs of THIS module.

    (a) "QA T6"-prefixed listings: their order_items, orders, and the listing
        rows themselves (reviews cascade with the product).
    (b) The demo-user review pairs this module creates on seeded products
        (SEEDED_SWEEP_PAIRS), then recompute those products' ratings so the
        stored values again match the remaining rows.
    Scoped strictly to this module's namespace; seeded rows and rows owned by
    other suites/users are never touched.
    """
    orphans = (
        service.table("products")
        .select("id")
        .like("name", f"{LISTING_NAME_PREFIX}%")
        .execute()
        .data
    )
    orphan_ids = [row["id"] for row in orphans]
    if orphan_ids:
        items = (
            service.table("order_items")
            .select("order_id")
            .in_("product_id", orphan_ids)
            .execute()
            .data
        )
        order_ids = sorted({row["order_id"] for row in items})
        if order_ids:
            service.table("order_items").delete().in_("order_id", order_ids).execute()
            service.table("orders").delete().in_("id", order_ids).execute()
        service.table("products").delete().in_("id", orphan_ids).execute()

    for product_name, emails in SEEDED_SWEEP_PAIRS:
        prods = (
            service.table("products")
            .select("id")
            .eq("name", product_name)
            .limit(1)
            .execute()
            .data
        )
        if not prods:
            continue
        pid = prods[0]["id"]
        for email in emails:
            profs = (
                service.table("profiles")
                .select("id")
                .eq("email", email)
                .limit(1)
                .execute()
                .data
            )
            if not profs:
                continue
            service.table("reviews").delete().eq("product_id", pid).eq(
                "user_id", profs[0]["id"]
            ).execute()
        recompute_rating(service, pid)


# ---------------------------------------------------------------- tracker ----

class QaReviewTracker:
    """Registers review rows created by a test (API or direct insert) and the
    products they touched; deletes the rows and recomputes ratings at teardown
    so seeded rating/review_count end exactly where the remaining rows imply."""

    def __init__(self, service: Client):
        self.service = service
        self._review_ids: list[str] = []
        self._product_ids: set[str] = set()

    def track(self, review_id: str, product_id: str) -> None:
        self._review_ids.append(review_id)
        self._product_ids.add(product_id)

    def create(self, client: TestClient, token: str, product_id: str, *,
               rating, comment=None, omit_comment: bool = False) -> dict:
        """POST a review as ``token``; asserts 200 (the route uses the default
        status — 201 would need an explicit status_code on the router) and
        registers the row for teardown."""
        resp = client.post(
            review_url(product_id),
            json=review_payload(rating, comment, omit_comment=omit_comment),
            headers=bearer(token),
        )
        assert resp.status_code == 200, (
            f"review create -> {resp.status_code}: {resp.json()}"
        )
        body = resp.json()
        self.track(body["id"], product_id)
        return body

    def insert_direct(self, product_id: str, user_id: str, *, rating,
                      comment=None) -> dict:
        """Direct service-client insert — plants a row bypassing the API
        (backstop/verification-ladder simulations). Tracked for teardown."""
        row = (
            self.service.table("reviews")
            .insert({
                "product_id": product_id,
                "user_id": user_id,
                "rating": rating,
                "comment": comment,
            })
            .execute()
            .data[0]
        )
        self.track(row["id"], product_id)
        return row

    def cleanup(self) -> None:
        # Delete rows first, then recompute so the product columns match the
        # remaining rows exactly (FR-21 maintenance done by the remover).
        for review_id in self._review_ids:
            try:
                self.service.table("reviews").delete().eq("id", review_id).execute()
            except Exception:
                pass  # teardown must never mask a test result
        for product_id in self._product_ids:
            try:
                recompute_rating(self.service, product_id)
            except Exception:
                pass


@pytest.fixture
def qa_reviews(service: Client) -> QaReviewTracker:
    """Per-test review tracker: deletes every created review and recomputes
    the touched products' rating/review_count — even when the test fails."""
    tracker = QaReviewTracker(service)
    yield tracker
    tracker.cleanup()


# ------------------------------------------------ module pristine snapshot ----

@pytest.fixture(scope="module")
def t6_pristine(service: Client) -> dict:
    """Baseline rating/review_count of the seeded products this module
    exercises, captured AFTER the crashed-run presweep so it reflects the true
    remaining-rows state. Compared byte-for-byte after the whole file runs."""
    presweep_t6_leftovers(service)
    rows = (
        service.table("products")
        .select("id,name,rating,review_count")
        .in_("name", PRISTINE_PRODUCT_NAMES)
        .execute()
        .data
    )
    found = {row["name"] for row in rows}
    missing = set(PRISTINE_PRODUCT_NAMES) - found
    assert not missing, f"seeded products missing from DB: {sorted(missing)}"
    return {
        row["id"]: {
            "name": row["name"],
            "rating": row["rating"],
            "review_count": row["review_count"],
        }
        for row in rows
    }


@pytest.fixture(autouse=True, scope="module")
def _t6_presweep(t6_pristine: dict):
    """Autouse so the presweep + snapshot are taken before the FIRST test in
    this module mutates anything."""
    yield
