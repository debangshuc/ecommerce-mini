"""Adversarial API tests for the T5 slice: orders/checkout (specs/03 Orders
section; FR-9, FR-17–FR-19, FR-25, FR-26; specs/02 place_order RPC contract).

Additive QA slice — no existing test file or production code is modified.

Coverage map (task spec):
  1. Happy path (aarav student-verified, buying priya/rohan-owned products):
     FR-9 math to the paisa (Decimal/ROUND_HALF_UP, independent recomputation)
     — subtotal pre-discount, discountAmount = Σ((price − roundHalfUp(price×0.9))×qty),
     delivery 0 iff POST-discount subtotal ≥ 499 else 49, total = subtotal −
     discount + delivery. BOTH delivery branches exercised, plus a third order
     that discriminates the pre- vs post-discount threshold basis
     (4× ₹125 = ₹500 pre-discount ≥ 499 but ₹450.00 post-discount < 499 →
     delivery must be 49). status "Processing"; items[].price = ORIGINAL unit
     price (RESOLVED ruling); items[].productId matches; shippingAddress
     formatted from the inline address.
  2. addressId flow: aarav's seeded default address → shippingAddress built
     from the stored row; unknown addressId → 400/404, never 5xx.
  3. Stock: an N-unit order decrements stock by exactly N and bumps
     popularity by 5×N (FR-26 via the RPC).
  4. Self-purchase (FR-25): aarav ordering his own listing → 400, no order row.
  5. Oversell (qty > stock) → 409 with OUT_OF_STOCK + the product id in the
     detail; zero-stock product (stock temporarily 0 via service client,
     restored in finally) → 409.
  6. PRICE_CHANGED: unreachable through the API by construction (the backend
     always sends the live price) — skipped; covered at RPC level by T1.
  7. Validation: empty items, quantity 0/negative, unknown productId, mixed
     valid+unknown items, invalid paymentMethod, missing address, unknown /
     malformed addressId, no auth / garbage bearer. Malformed ids are
     xfail(strict=False) — see the PRODUCTION BUG reasons below.
  8. Non-verified buyer (priya): discountAmount == 0 (key present), totals =
     subtotal + delivery, plus the exact ₹499.00 boundary (delivery waived AT
     the threshold — >= semantics).
  9. GET /api/orders: exactly the caller's own orders (full-set DB equality
     both directions), newest first (created_at desc), exact camelCase key
     sets on Order and OrderItem, items match what was ordered.
  10. DB integrity: orders.discount_amount stored; order_items.unit_price =
      ORIGINAL price; the API payload carries the original too.
  11. Cleanup: every order + order_item deleted, every stock/popularity
      change rolled back (qa_orders tracker), final pristine test proves the
      seeded products are byte-identical after the whole file runs.

Cleanup: see t5_helpers.py. No secret, token, or .env value is ever printed.
"""

import time
import uuid
from datetime import datetime
from decimal import Decimal

import pytest
from app.core.config import get_settings
from t3a_helpers import (  # noqa: F401 — fixtures re-exported for pytest
    GARBAGE_BEARER,
    aarav_id,
    service_profile,
)
from t3b_helpers import priya_id  # noqa: F401 — fixture re-exported for pytest
from t4_helpers import (  # noqa: F401 — fixtures re-exported for pytest
    create_listing,
    qa_listings,
    sell_category,
)
from t5_helpers import (
    BOUNDARY_499_A,
    BOUNDARY_499_B,
    DB_INTEGRITY_PRODUCT,
    INLINE_ADDRESS,
    ORDERS,
    OVER_THRESHOLD_PRODUCT,
    PRE_POST_BOUNDARY_PRODUCT,
    ROHAN_EMAIL,
    SELF_PURCHASE_PRODUCT,
    STOCK_TEST_PRODUCT,
    UNDER_THRESHOLD_PRODUCT,
    ZERO_STOCK_PRODUCT,
    _load_pristine_snapshot,  # noqa: F401 — autouse: snapshot before first test
    aarav_token_m,  # noqa: F401 — module-scoped login (GoTrue 429 budget)
    assert_money,
    assert_order_shape,
    db_order_ids,
    db_order_items,
    db_order_row,
    db_order_rows_with_dates,
    db_product_field,
    default_address,
    format_db_address,
    fr9_totals,
    inline_address_text,
    line,
    module_client,  # noqa: F401 — dependency of the module-scoped token fixtures
    order_payload,
    owned_product,
    priya_token_m,  # noqa: F401 — module-scoped login (GoTrue 429 budget)
    pristine_products,  # noqa: F401 — fixture re-exported for pytest
    qa_orders,  # noqa: F401 — fixture re-exported for pytest
)

MALFORMED_ID_404_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): POST /api/orders with a "
    "malformed productId lets the invalid uuid reach PostgREST inside the "
    ".in_() product lookup (app/services/orders.py create_order), which "
    "raises APIError 22P02 'invalid input syntax for type uuid' OUTSIDE the "
    "RPC try/except; the router's blanket `except APIError` then answers 503 "
    "'Could not place the order — try again'. specs/03 conventions and the "
    "T3a/T3b precedent (malformed ids are client errors -> 404, never 5xx; "
    "app/api/deps.uuid_or_404 exists for exactly this) require 404. Fix: "
    "validate item product ids before querying."
)

MALFORMED_ADDRESS_ID_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): POST /api/orders with a "
    "malformed addressId lets the invalid uuid reach PostgREST inside "
    "_resolve_shipping_address (.eq('id', ...)), raising APIError 22P02 that "
    "the router maps to 503. A malformed addressId is a client input problem: "
    "specs/03 requires a 4xx (400/404), never a 5xx. Fix: validate the id "
    "before querying (uuid_or_404-style)."
)

DUPLICATE_LINES_OVERSELL_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): duplicate line items for the "
    "same product bypass the combined-quantity stock check. The API pre-check "
    "(app/services/orders.py: product['stock'] < item.quantity, evaluated per "
    "line) and the place_order RPC pass 1 (schema.sql validates each jsonb "
    "item against the not-yet-decremented stock) both accept 2+2 units "
    "against stock 3; RPC pass 2 then drives stock to -1, violates "
    "CHECK (stock >= 0), the whole transaction dies with a check-constraint "
    "APIError and the router answers a generic 400 'Could not place the order "
    "— try again'. FR-18/specs-02 require 409 OUT_OF_STOCK:<product_id> for "
    "insufficient stock. Fix: aggregate quantities per product before "
    "validating (API side and/or inside the RPC)."
)


# --------------------------------------------------------------- fixtures ----

@pytest.fixture(scope="module")
def rohan_id(service):
    """Seeded rohan profile id (no login exists for him — he is only a seller)."""
    return service_profile(service, ROHAN_EMAIL)["id"]


def _threshold() -> Decimal:
    return Decimal(str(get_settings().free_delivery_threshold))


# ================================================== 1. happy paths (FR-9) ====

def test_verified_under_threshold_inline_address(
    client, service, aarav_token_m, priya_id, qa_orders
):
    """Verified buyer, single line, post-discount subtotal < 499 → delivery 49.
    Every money field asserted to the paisa against independent FR-9 math."""
    product = owned_product(service, UNDER_THRESHOLD_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(product["id"], 1)], "Cash on Delivery", address=INLINE_ADDRESS),
    )
    assert_order_shape(body)

    want = fr9_totals([(product["price"], 1)], verified=True)
    assert want["post"] < _threshold(), "test premise: this order must be under the threshold"

    assert_money(body["subtotal"], want["subtotal"], "subtotal (pre-discount)")
    assert_money(body["discountAmount"], want["discount"], "discountAmount")
    assert_money(body["deliveryCharge"], want["delivery"], "deliveryCharge")
    assert_money(body["total"], want["total"], "total")
    assert Decimal(str(body["total"])) == (
        Decimal(str(body["subtotal"]))
        - Decimal(str(body["discountAmount"]))
        + Decimal(str(body["deliveryCharge"]))
    ), "FR-9 identity: total = subtotal - discountAmount + deliveryCharge"

    # items[]: ORIGINAL unit price (RESOLVED ruling), productId/quantity/name/image
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["productId"] == product["id"]
    assert item["quantity"] == 1
    assert_money(item["price"], Decimal(str(product["price"])), "items[0].price (original unit price)")
    assert item["name"] == product["name"]
    assert item["image"] == product["image"]

    assert body["status"] == "Processing"  # FR-19
    assert body["paymentMethod"] == "Cash on Delivery"
    assert body["shippingAddress"] == inline_address_text()
    uuid.UUID(body["id"])  # valid uuid
    datetime.fromisoformat(body["date"])  # parseable timestamp


def test_verified_over_threshold_address_id_flow(
    client, service, aarav_token_m, aarav_id, priya_id, qa_orders
):
    """Verified buyer, 2 lines worth, post-discount ≥ 499 → delivery 0.
    Address comes from addressId (aarav's seeded default) — shippingAddress
    must be formatted from the stored row."""
    product = owned_product(service, OVER_THRESHOLD_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])
    address = default_address(service, aarav_id)

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload(
            [line(product["id"], 2)],
            "UPI on Delivery",
            addressId=str(address["id"]),
        ),
    )
    assert_order_shape(body)

    want = fr9_totals([(product["price"], 2)], verified=True)
    assert want["post"] >= _threshold(), "test premise: post-discount must reach the threshold"

    assert_money(body["subtotal"], want["subtotal"], "subtotal")
    assert_money(body["discountAmount"], want["discount"], "discountAmount")
    assert_money(body["deliveryCharge"], Decimal("0"), "deliveryCharge (free ≥ 499 post-discount)")
    assert_money(body["total"], want["total"], "total")

    assert body["items"][0]["productId"] == product["id"]
    assert body["items"][0]["quantity"] == 2
    assert_money(body["items"][0]["price"], Decimal(str(product["price"])), "items[0].price (original)")
    assert body["status"] == "Processing"
    assert body["paymentMethod"] == "UPI on Delivery"
    assert body["shippingAddress"] == format_db_address(address)


def test_delivery_threshold_uses_post_discount_subtotal(
    client, service, aarav_token_m, priya_id, qa_orders
):
    """Discriminator: 4× ₹125 = ₹500 pre-discount (≥ 499) but ₹450.00 after the
    10% student discount (< 499). The threshold must be checked POST-discount
    (FR-9): delivery 49, not free. An implementation using the pre-discount
    subtotal would wrongly waive delivery."""
    product = owned_product(service, PRE_POST_BOUNDARY_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(product["id"], 4)], "Cash on Delivery", address=INLINE_ADDRESS),
    )
    assert_order_shape(body)

    want = fr9_totals([(product["price"], 4)], verified=True)
    assert want["subtotal"] >= _threshold() > want["post"], (
        "test premise: pre-discount ≥ 499 > post-discount"
    )

    assert_money(body["subtotal"], want["subtotal"], "subtotal")
    assert_money(body["discountAmount"], want["discount"], "discountAmount")
    assert_money(body["deliveryCharge"], Decimal(str(get_settings().delivery_charge)),
                 "deliveryCharge (post-discount basis → chargeable)")
    assert_money(body["total"], want["total"], "total")


# ==================================== 2/3. stock, popularity, addressId ====

def test_order_decrements_stock_and_bumps_popularity(
    client, service, aarav_token_m, priya_id, qa_orders
):
    """FR-26 via the RPC: an N-unit order lowers stock by exactly N and bumps
    popularity by 5×N (verified against before-values read from the DB)."""
    product = owned_product(service, STOCK_TEST_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])
    stock_before = db_product_field(service, product["id"], "stock")
    pop_before = db_product_field(service, product["id"], "popularity")

    qty = 2
    qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(product["id"], qty)], "Cash on Delivery", address=INLINE_ADDRESS),
    )

    assert db_product_field(service, product["id"], "stock") == stock_before - qty, (
        f"stock must drop by exactly {qty}"
    )
    assert db_product_field(service, product["id"], "popularity") == pop_before + 5 * qty, (
        f"popularity must rise by exactly 5×{qty} (FR-26)"
    )


def test_address_id_from_seeded_default_is_used(
    client, service, aarav_token_m, aarav_id, priya_id, qa_orders
):
    """addressId flow covered end-to-end in the over-threshold test; this
    companion asserts the NON-default seeded address also formats correctly."""
    product = owned_product(service, STOCK_TEST_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])
    rows = (
        service.table("addresses")
        .select("*")
        .eq("user_id", aarav_id)
        .eq("is_default", False)
        .limit(1)
        .execute()
        .data
    )
    assert rows, "aarav must have a seeded non-default address"
    address = rows[0]

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload(
            [line(product["id"], 1)],
            "Cash on Delivery",
            addressId=str(address["id"]),
        ),
    )
    assert body["shippingAddress"] == format_db_address(address), (
        "shippingAddress must be built from the addressId row (not the buyer profile)"
    )


# ==================================================== 4. self-purchase ======

def test_self_purchase_own_listing_400_no_order_row(
    client, service, aarav_token_m, aarav_id, qa_orders
):
    """FR-25: aarav ordering his own seeded listing → 400; nothing persisted."""
    product = owned_product(service, SELF_PURCHASE_PRODUCT, aarav_id)
    qa_orders.snapshot_product(product["id"])  # backstop; nothing should change
    stock_before = db_product_field(service, product["id"], "stock")
    orders_before = db_order_ids(service, aarav_id)

    resp = client.post(
        ORDERS,
        json=order_payload([line(product["id"], 1)], "Cash on Delivery", address=INLINE_ADDRESS),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 400, (
        f"self-purchase must be 400 (FR-25), got {resp.status_code}"
    )
    assert "detail" in resp.json()

    assert db_order_ids(service, aarav_id) == orders_before, "no order row may be created"
    assert db_product_field(service, product["id"], "stock") == stock_before


# ==================================================== 5. stock conflicts ====

def test_oversell_409_with_product_id(
    client, service, aarav_token_m, aarav_id, priya_id, qa_orders
):
    """qty > stock → 409, detail carries OUT_OF_STOCK and the product id; no
    partial stock decrement, no order row."""
    product = owned_product(service, DB_INTEGRITY_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])
    stock_before = db_product_field(service, product["id"], "stock")
    assert stock_before > 0, "test premise: seeded stock must be positive"
    orders_before = db_order_ids(service, aarav_id)

    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(product["id"], stock_before + 3)],
            "Cash on Delivery",
            address=INLINE_ADDRESS,
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 409, f"oversell must be 409, got {resp.status_code}"
    detail = resp.json()["detail"]
    assert "OUT_OF_STOCK" in detail
    assert product["id"] in detail, "409 detail must carry the offending product id"

    assert db_product_field(service, product["id"], "stock") == stock_before, (
        "rejected order must not touch stock"
    )
    assert db_order_ids(service, aarav_id) == orders_before


def test_zero_stock_product_409(
    client, service, aarav_token_m, aarav_id, priya_id, qa_orders
):
    """A zero-stock product cannot be ordered → 409 OUT_OF_STOCK:<id>.
    Stock is temporarily forced to 0 via the service client and restored in
    finally (tracker teardown is the backstop)."""
    product = owned_product(service, ZERO_STOCK_PRODUCT, priya_id)
    original_stock = db_product_field(service, product["id"], "stock")
    qa_orders.snapshot_product(product["id"])
    pop_before = db_product_field(service, product["id"], "popularity")
    orders_before = db_order_ids(service, aarav_id)

    try:
        service.table("products").update({"stock": 0}).eq("id", product["id"]).execute()

        resp = client.post(
            ORDERS,
            json=order_payload([line(product["id"], 1)], "Cash on Delivery", address=INLINE_ADDRESS),
            headers={"Authorization": f"Bearer {aarav_token_m}"},
        )
        assert resp.status_code == 409, f"zero-stock order must be 409, got {resp.status_code}"
        detail = resp.json()["detail"]
        assert "OUT_OF_STOCK" in detail
        assert product["id"] in detail

        assert db_product_field(service, product["id"], "popularity") == pop_before
        assert db_order_ids(service, aarav_id) == orders_before
    finally:
        service.table("products").update({"stock": original_stock}).eq(
            "id", product["id"]
        ).execute()


def test_price_changed_not_reachable_through_api():
    """PRICE_CHANGED (<id>) cannot fire through the API: create_order always
    sends each product's CURRENT price as expected_unit_price, so the RPC's
    re-check can never mismatch. Covered at RPC level by the T1 acceptance
    checks (stale price → PRICE_CHANGED)."""
    pytest.skip(
        "PRICE_CHANGED is unreachable through POST /api/orders by construction "
        "(the backend always sends the live price); covered at RPC level by T1."
    )


# ==================================================== 7. validation matrix ====

def test_empty_items_400(client, aarav_token_m):
    resp = client.post(
        ORDERS,
        json=order_payload([], "Cash on Delivery", address=INLINE_ADDRESS),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 400, f"empty items must be 400, got {resp.status_code}"
    assert "detail" in resp.json()


@pytest.mark.parametrize("qty", [0, -3], ids=["zero", "negative"])
def test_quantity_must_be_positive_400(client, service, aarav_token_m, priya_id, qty):
    product = owned_product(service, UNDER_THRESHOLD_PRODUCT, priya_id)
    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(product["id"], qty)], "Cash on Delivery", address=INLINE_ADDRESS
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 400, f"quantity {qty} must be 400, got {resp.status_code}"


def test_unknown_product_404(client, aarav_token_m):
    unknown = str(uuid.uuid4())
    resp = client.post(
        ORDERS,
        json=order_payload([line(unknown, 1)], "Cash on Delivery", address=INLINE_ADDRESS),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 404, f"unknown productId must be 404, got {resp.status_code}"
    assert unknown in resp.json()["detail"]


@pytest.mark.xfail(strict=False, reason=MALFORMED_ID_404_REASON)
def test_malformed_product_id_404(client, aarav_token_m):
    resp = client.post(
        ORDERS,
        json=order_payload([line("not-a-uuid", 1)], "Cash on Delivery", address=INLINE_ADDRESS),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 404, (
        f"malformed productId must be 404 (client error), got {resp.status_code}"
    )


def test_mixed_valid_and_unknown_products_404(
    client, service, aarav_token_m, priya_id
):
    valid = owned_product(service, UNDER_THRESHOLD_PRODUCT, priya_id)
    unknown = str(uuid.uuid4())
    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(valid["id"], 1), line(unknown, 1)],
            "Cash on Delivery",
            address=INLINE_ADDRESS,
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 404, (
        f"mixed valid+unknown items must be 404, got {resp.status_code}"
    )
    assert unknown in resp.json()["detail"]
    assert valid["id"] not in resp.json()["detail"]


@pytest.mark.parametrize("method", ["card", "upi", "cash on delivery", "UPI"])
def test_invalid_payment_method_400(client, service, aarav_token_m, priya_id, method):
    product = owned_product(service, UNDER_THRESHOLD_PRODUCT, priya_id)
    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(product["id"], 1)], method, address=INLINE_ADDRESS
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 400, (
        f"paymentMethod {method!r} must be 400 (exact enum only), got {resp.status_code}"
    )


def test_missing_address_400(client, service, aarav_token_m, priya_id):
    product = owned_product(service, UNDER_THRESHOLD_PRODUCT, priya_id)
    payload = order_payload([line(product["id"], 1)], "Cash on Delivery")
    assert "addressId" not in payload and "address" not in payload
    resp = client.post(
        ORDERS, json=payload, headers={"Authorization": f"Bearer {aarav_token_m}"}
    )
    assert resp.status_code == 400, (
        f"missing address must be 400, got {resp.status_code}"
    )


def test_unknown_address_id_400_or_404(client, aarav_token_m):
    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(str(uuid.uuid4()), 1)],
            "Cash on Delivery",
            addressId="00000000-0000-0000-0000-000000000000",
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code in (400, 404), (
        f"unknown addressId must be a 4xx (400/404), got {resp.status_code}"
    )


@pytest.mark.xfail(strict=False, reason=MALFORMED_ADDRESS_ID_REASON)
def test_malformed_address_id_400_or_404(client, aarav_token_m):
    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(str(uuid.uuid4()), 1)], "Cash on Delivery", addressId="garbage!!"
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code in (400, 404), (
        f"malformed addressId must be a 4xx (400/404), got {resp.status_code}"
    )


@pytest.mark.parametrize("method", ["post", "get"])
def test_orders_require_auth_401(client, method):
    payload = order_payload(
        [line("00000000-0000-0000-0000-000000000000", 1)],
        "Cash on Delivery",
        address=INLINE_ADDRESS,
    )
    if method == "post":
        resp = client.post(ORDERS, json=payload)
    else:
        resp = client.get(ORDERS)
    assert resp.status_code == 401, f"unauthenticated {method.upper()} must be 401"


def test_orders_garbage_bearer_401(client):
    resp = client.get(ORDERS, headers={"Authorization": GARBAGE_BEARER})
    assert resp.status_code == 401


# ============================================ 8. non-verified buyer (priya) ====

def test_non_verified_buyer_pays_full_price(
    client, service, priya_token_m, aarav_id, qa_orders
):
    """priya (gmail → not student-verified): discountAmount must be present
    and exactly 0; totals = subtotal + delivery. Classmate Notebook is
    aarav-owned, so this is a legal cross-seller purchase."""
    product = owned_product(service, SELF_PURCHASE_PRODUCT, aarav_id)
    qa_orders.snapshot_product(product["id"])

    body = qa_orders.place(
        client,
        priya_token_m,
        order_payload([line(product["id"], 3)], "Cash on Delivery", address=INLINE_ADDRESS),
    )
    assert_order_shape(body)

    want = fr9_totals([(product["price"], 3)], verified=False)
    assert want["discount"] == Decimal("0")

    assert "discountAmount" in body, "discountAmount is additive on every Order payload"
    assert_money(body["discountAmount"], Decimal("0"), "discountAmount (non-verified)")
    assert_money(body["subtotal"], want["subtotal"], "subtotal")
    assert_money(body["deliveryCharge"], want["delivery"], "deliveryCharge")
    assert_money(body["total"], want["subtotal"] + want["delivery"], "total (no discount math)")
    assert_money(body["items"][0]["price"], Decimal(str(product["price"])), "items[0].price (original)")


def test_free_delivery_waived_at_exact_499_boundary(
    client, service, priya_token_m, aarav_id, rohan_id, qa_orders
):
    """Boundary: non-verified subtotal of exactly ₹499.00 → delivery waived
    (>= semantics, FR-9). 1× ₹99 + 10× ₹40 = ₹499, neither line owned by the
    buyer."""
    a = owned_product(service, BOUNDARY_499_A, aarav_id)   # 99.00
    b = owned_product(service, BOUNDARY_499_B, rohan_id)   # 40.00
    qa_orders.snapshot_product(a["id"])
    qa_orders.snapshot_product(b["id"])

    body = qa_orders.place(
        client,
        priya_token_m,
        order_payload(
            [line(a["id"], 1), line(b["id"], 10)], "Cash on Delivery", address=INLINE_ADDRESS
        ),
    )
    assert_order_shape(body)

    want = fr9_totals([(a["price"], 1), (b["price"], 10)], verified=False)
    assert want["subtotal"] == _threshold(), "test premise: subtotal exactly ₹499"

    assert_money(body["subtotal"], want["subtotal"], "subtotal (exactly 499)")
    assert_money(body["deliveryCharge"], Decimal("0"), "deliveryCharge (waived AT the threshold)")
    assert_money(body["total"], want["total"], "total")
    assert len(body["items"]) == 2


# ================================================= 9. GET /api/orders ========

def test_get_orders_own_only_newest_first_exact_shape(
    client, service, aarav_token_m, priya_token_m, aarav_id, priya_id, qa_orders
):
    """Two fresh orders (100 ms apart) must surface newest-first, the returned
    list must equal aarav's DB order set exactly (isolation both ways), every
    payload must carry the exact camelCase key set, and items must match what
    was ordered."""
    p1 = owned_product(service, ZERO_STOCK_PRODUCT, priya_id)   # 35.00
    p2 = owned_product(service, STOCK_TEST_PRODUCT, priya_id)   # 45.00
    qa_orders.snapshot_product(p1["id"])
    qa_orders.snapshot_product(p2["id"])

    first = qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(p1["id"], 1)], "Cash on Delivery", address=INLINE_ADDRESS),
    )
    time.sleep(0.1)  # guarantee distinct created_at
    second = qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(p2["id"], 2)], "UPI on Delivery", address=INLINE_ADDRESS),
    )

    resp = client.get(ORDERS, headers={"Authorization": f"Bearer {aarav_token_m}"})
    assert resp.status_code == 200, f"GET /orders -> {resp.status_code}"
    body = resp.json()
    assert isinstance(body, list)

    ids = [o["id"] for o in body]
    assert len(ids) == len(set(ids)), "duplicate order ids in the list"
    assert set(ids) == db_order_ids(service, aarav_id), (
        "GET /orders must return exactly the caller's own orders (both directions)"
    )

    # newest first
    assert ids[0] == second["id"] and ids[1] == first["id"], (
        f"two fresh orders must lead the list newest-first, got {ids[:2]}"
    )
    dates = db_order_rows_with_dates(service, ids)
    parsed = [datetime.fromisoformat(dates[oid]) for oid in ids]
    assert parsed == sorted(parsed, reverse=True), (
        "whole list must be ordered created_at desc"
    )

    for order in body:
        assert_order_shape(order)
        assert order["status"] in (
            "Processing", "Shipped", "Out for Delivery", "Delivered", "Cancelled"
        )
        datetime.fromisoformat(order["date"])

    # items match what was ordered (and the fresh reads agree with the creates)
    got_first = next(o for o in body if o["id"] == first["id"])
    got_second = next(o for o in body if o["id"] == second["id"])
    assert got_first["items"] == first["items"]
    assert got_second["items"] == second["items"]
    assert [(i["productId"], i["quantity"]) for i in got_first["items"]] == [(p1["id"], 1)]
    assert [(i["productId"], i["quantity"]) for i in got_second["items"]] == [(p2["id"], 2)]
    assert_money(got_first["items"][0]["price"], Decimal(str(p1["price"])), "first order item price")
    assert_money(got_second["items"][0]["price"], Decimal(str(p2["price"])), "second order item price")
    assert_money(got_first["discountAmount"], fr9_totals([(p1["price"], 1)], verified=True)["discount"],
                 "first order discountAmount")
    assert_money(got_second["discountAmount"], fr9_totals([(p2["price"], 2)], verified=True)["discount"],
                 "second order discountAmount")

    # cross-user isolation: priya never sees aarav's orders
    resp_priya = client.get(ORDERS, headers={"Authorization": f"Bearer {priya_token_m}"})
    assert resp_priya.status_code == 200
    priya_ids = {o["id"] for o in resp_priya.json()}
    assert priya_ids == db_order_ids(service, priya_id)
    assert set(ids).isdisjoint(priya_ids), "buyer scoping leaked across users"


# ================================================ 10. DB row integrity =======

def test_db_rows_store_discount_and_original_unit_price(
    client, service, aarav_token_m, aarav_id, priya_id, qa_orders
):
    """orders.discount_amount is persisted; order_items.unit_price keeps the
    ORIGINAL (pre-discount) price — and the API payload carries the original
    too (RESOLVED ruling: both DB and API expose the original)."""
    product = owned_product(service, DB_INTEGRITY_PRODUCT, priya_id)
    qa_orders.snapshot_product(product["id"])

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload([line(product["id"], 1)], "UPI on Delivery", address=INLINE_ADDRESS),
    )
    want = fr9_totals([(product["price"], 1)], verified=True)

    row = db_order_row(service, body["id"])
    assert row is not None, "order row must exist"
    assert row["buyer_id"] == aarav_id
    assert row["status"] == "Processing"
    assert row["payment_method"] == "UPI on Delivery"
    assert row["shipping_address"] == inline_address_text()
    assert_money(row["subtotal"], want["subtotal"], "DB orders.subtotal")
    assert_money(row["discount_amount"], want["discount"], "DB orders.discount_amount (stored)")
    assert_money(row["delivery_charge"], want["delivery"], "DB orders.delivery_charge")
    assert_money(row["total"], want["total"], "DB orders.total")

    items = db_order_items(service, body["id"])
    assert len(items) == 1
    assert items[0]["product_id"] == product["id"]
    assert items[0]["quantity"] == 1
    assert items[0]["name"] == product["name"]
    assert_money(items[0]["unit_price"], Decimal(str(product["price"])),
                 "DB order_items.unit_price (original pre-discount price)")

    # API and DB agree on the ORIGINAL price (the ruling)
    assert_money(body["items"][0]["price"], Decimal(str(product["price"])),
                 "API items[0].price (original, matches DB unit_price)")


# ============================ 14/15. duplicate line items (same product) =====

def test_duplicate_lines_same_product_aggregates(
    client, service, aarav_token_m, priya_token_m, sell_category, qa_listings, qa_orders
):
    """Duplicate lines of one product are a legal cart shape: 1+2 units of a
    stock-3 QA listing must aggregate cleanly — FR-9 money over both lines,
    stock −3, popularity +15, two order_items rows."""
    listing = create_listing(client, priya_token_m, qa_listings, sell_category,
                             price=49.5, stock=3)
    qa_orders.snapshot_product(listing["id"])
    pop_before = listing["popularity"]

    body = qa_orders.place(
        client,
        aarav_token_m,
        order_payload(
            [line(listing["id"], 1), line(listing["id"], 2)],
            "Cash on Delivery",
            address=INLINE_ADDRESS,
        ),
    )
    assert_order_shape(body)

    want = fr9_totals([(49.5, 1), (49.5, 2)], verified=True)
    assert_money(body["subtotal"], want["subtotal"], "subtotal (1+2 units)")
    assert_money(body["discountAmount"], want["discount"], "discountAmount")
    assert_money(body["total"], want["total"], "total")

    assert sorted(i["quantity"] for i in body["items"]) == [1, 2]
    assert all(i["productId"] == listing["id"] for i in body["items"])

    assert db_product_field(service, listing["id"], "stock") == 0, "3 units must leave stock"
    assert db_product_field(service, listing["id"], "popularity") == pop_before + 15
    assert len(db_order_items(service, body["id"])) == 2


@pytest.mark.xfail(strict=False, reason=DUPLICATE_LINES_OVERSELL_REASON)
def test_duplicate_lines_exceeding_stock_409(
    client, service, aarav_token_m, priya_token_m, sell_category, qa_listings
):
    """Adversarial: two lines of the same product whose COMBINED quantity
    (2+2) exceeds stock (3) is insufficient stock — FR-18/specs-02 demand 409
    OUT_OF_STOCK:<product_id>. Currently the per-line checks both pass, the
    RPC's second decrement violates CHECK (stock >= 0), the transaction rolls
    back and the caller gets a misleading 400 'try again'."""
    listing = create_listing(client, priya_token_m, qa_listings, sell_category,
                             price=10, stock=3)

    resp = client.post(
        ORDERS,
        json=order_payload(
            [line(listing["id"], 2), line(listing["id"], 2)],
            "Cash on Delivery",
            address=INLINE_ADDRESS,
        ),
        headers={"Authorization": f"Bearer {aarav_token_m}"},
    )
    assert resp.status_code == 409, (
        f"combined quantity above stock must be 409 OUT_OF_STOCK, got {resp.status_code}"
    )
    detail = resp.json()["detail"]
    assert "OUT_OF_STOCK" in detail
    assert listing["id"] in detail
    assert db_product_field(service, listing["id"], "stock") == 3, (
        "rejected order must not touch stock"
    )


# ============================================== 11. pristine final check =====

def test_zz_seeded_products_restored_after_module(service, pristine_products):
    """Final proof for the cleanup contract: after every test in this file,
    each seeded product this module touched has its original stock, popularity,
    price, is_sold and seller_id (orders are deleted by the qa_orders
    tracker; stock/popularity are rolled back to the pre-order snapshot)."""
    rows = (
        service.table("products")
        .select("id,name,price,stock,popularity,is_sold,seller_id")
        .in_("id", list(pristine_products))
        .execute()
        .data
    )
    live = {row["id"]: row for row in rows}
    for pid, snap in pristine_products.items():
        row = live[pid]
        assert row["stock"] == snap["stock"], (
            f"stock not restored for seeded product {snap['name']!r}"
        )
        assert row["popularity"] == snap["popularity"], (
            f"popularity not restored for seeded product {snap['name']!r}"
        )
        assert Decimal(str(row["price"])) == Decimal(str(snap["price"])), (
            f"price changed for seeded product {snap['name']!r}"
        )
        assert row["is_sold"] == snap["is_sold"], (
            f"is_sold changed for seeded product {snap['name']!r}"
        )
        assert row["seller_id"] == snap["seller_id"], (
            f"seller changed for seeded product {snap['name']!r}"
        )
