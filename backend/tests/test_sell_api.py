"""Adversarial API tests for the T4 slice: sell + uploads (specs/03 sell
section; FR-14–FR-16; schema.sql order-history safety).

Additive QA slice — no existing test file or production code is modified.

Coverage map (task spec):
  1. POST /api/products happy path — 200 camelCase Product shape, appears in
     GET /api/products (total grows) AND in GET /api/feed/products at
     limit=100 (a listing outside the viewer's picks legitimately ranks low —
     FR-10 working as specced), popularity starts at the base value 5 (FR-16).
  2. FR-14 validation matrix on POST — price 0/100001/negative, stock 0/1000/
     negative, name empty/whitespace/121 chars, description 2001 chars,
     unknown categorySlug → all 400 {"detail"}; missing name/categorySlug/
     price/stock → 422; boundaries price 0.01 & 100000, stock 1 & 999,
     name 120, description 2000 → 200 (cleaned up).
  3. GET /api/my/listings — exactly the caller's rows (full-set DB equality),
     includes sold + zero-stock listings, every row carries viewCount.
  4. PATCH /api/products/{id} — non-owner 403, owner edits hit the DB, stock 0
     allowed, isSold hides from /products + feed but stays in /my/listings
     (restored after), unknown/malformed id → 404 (never 500), price 100001
     → 400, empty patch is a no-op.
  5. DELETE /api/products/{id} — non-owner 403, owner {ok:true} then detail
     404, gone from /products + feed, malformed id 404, historical order_items
     survive with product_id NULL'd (ON DELETE SET NULL).
  6. POST /api/uploads/image — anonymous 401, PNG/JPEG/WebP → 200 {url} with
     a publicly GET-able URL, text/plain / >5 MB / empty / undeclared type
     → 400; every uploaded object removed from the bucket in teardown.
  7. Ownership integrity — two sellers, neither can PATCH/DELETE the other's
     listing, /my/listings full-set matches each seller's DB rows.
  8. Seeded-state pristine check — 28 products, popularity map unchanged.

Cleanup: see t4_helpers.py — created listings are hard-deleted and uploaded
objects removed even when a test fails mid-way. Seeded products are never
mutated (non-owner probes only ever get 403s). No secret, token, or .env
value is ever printed.
"""

import base64
import uuid

import httpx
import pytest
from t3a_helpers import (  # noqa: F401 — fixtures re-exported for pytest
    FEED,
    PRODUCTS,
    aarav_id,
    aarav_token,
    assert_product_shape,
    bearer,
    expected_discounted_price,
    lenient_client,
    priya_token,
)
from t3b_helpers import priya_id  # noqa: F401 — fixture re-exported for pytest

from t4_helpers import (
    MY_LISTINGS,
    UPLOADS,
    assert_listing_shape,
    create_listing,
    db_product,
    feed_product_ids,
    listing_url,
    products_total,
    qa_listing_payload,
    qa_listings,  # noqa: F401 — fixture re-exported for pytest
    qa_uploads,  # noqa: F401 — fixture re-exported for pytest
    search_products,
    seeded_snapshot,  # noqa: F401 — fixture re-exported for pytest
    sell_category,  # noqa: F401 — fixture re-exported for pytest
    storage_path_from_url,
    unique_listing_name,
)

# A real 1x1 PNG — used for upload round-trips.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
assert PNG_1X1.startswith(b"\x89PNG"), "fixture PNG bytes must be a real PNG"
JPEG_MINIMAL = b"\xff\xd8\xff\xe0" + b"\x00" * 32  # JPEG magic + padding
WEBP_MINIMAL = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 20  # RIFF/WEBP magic
OVER_LIMIT_BYTES = 5 * 1024 * 1024 + 1  # one byte past the FR/spec limit


# ============================================================================
# 1. POST /api/products — happy path (FR-14, FR-16)
# ============================================================================

def test_create_happy_path_shape_catalog_feed_and_base_popularity(
    client, aarav_token, aarav_id, service, qa_listings, sell_category,
):
    total_before = products_total(client)

    body = create_listing(
        client, aarav_token, qa_listings, sell_category,
        price=49.5, stock=3, brand="QA Brand", tags=["qa", "t4"],
    )

    # camelCase frontend Product contract; aarav is student-verified (FR-8).
    assert_product_shape(body, discounted=True)
    assert body["price"] == 49.5
    assert body["stock"] == 3
    assert body["category"] == sell_category
    assert body["brand"] == "QA Brand"
    assert body["tags"] == ["qa", "t4"]
    assert body["discountedPrice"] == expected_discounted_price(49.5)

    # FR-16: popularity starts at the base value 5 — payload AND database.
    assert body["popularity"] == 5
    row = db_product(service, body["id"])
    assert row is not None, "created listing must exist in the DB"
    assert row["popularity"] == 5
    assert row["is_sold"] is False
    assert row["seller_id"] == aarav_id

    # Appears in /api/products — by name, and the total grows by exactly 1.
    found = search_products(client, body["name"])
    assert [item["id"] for item in found["items"]] == [body["id"]]
    assert found["total"] == 1
    assert products_total(client) == total_before + 1

    # Appears in the personalized feed at limit=100 (FR-10): the listing's
    # category is outside aarav's picks so it legitimately ranks low — but the
    # 100-item page still contains it.
    assert body["id"] in feed_product_ids(client, aarav_token)


def test_create_popularity_is_not_inflated_by_creation(
    client, aarav_token, service, qa_listings, sell_category,
):
    """Base value must be exactly 5 — no create-time view/popularity bump."""
    body = create_listing(client, aarav_token, qa_listings, sell_category)
    row = db_product(service, body["id"])
    assert row["popularity"] == 5
    views = (
        service.table("product_views")
        .select("id")
        .eq("product_id", body["id"])
        .execute()
        .data
    )
    assert views == [], "creating a listing must not record any product_views row"


def test_create_echoes_image_and_images_list(client, aarav_token, qa_listings, sell_category):
    url = "https://example.com/qa-t4.png"
    single = create_listing(
        client, aarav_token, qa_listings, sell_category, image=url,
    )
    assert single["image"] == url
    assert single["images"] == [url]

    multi = create_listing(
        client, aarav_token, qa_listings, sell_category,
        image=url, images=[url, "https://example.com/qa-t4-2.png"],
    )
    assert multi["images"] == [url, "https://example.com/qa-t4-2.png"]


# ============================================================================
# 2. POST /api/products — FR-14 validation matrix
# ============================================================================

BAD_CREATE_CASES = [
    ("price-zero", {"price": 0}),
    ("price-over-max", {"price": 100001}),
    ("price-negative", {"price": -10}),
    ("stock-zero", {"stock": 0}),
    ("stock-over-max", {"stock": 1000}),
    ("stock-negative", {"stock": -1}),
    ("name-empty", {"name": ""}),
    ("name-whitespace", {"name": "   "}),
    ("name-121-chars", {"name": "x" * 121}),
    ("description-2001-chars", {"description": "d" * 2001}),
    ("unknown-category", {"categorySlug": "qa-not-a-real-category"}),
]


@pytest.mark.parametrize("case,overrides", BAD_CREATE_CASES, ids=[c[0] for c in BAD_CREATE_CASES])
def test_create_validation_matrix_400(
    client, aarav_token, service, sell_category, case, overrides,
):
    payload = qa_listing_payload(sell_category, **overrides)
    resp = client.post(PRODUCTS, json=payload, headers=bearer(aarav_token))
    assert resp.status_code == 400, f"{case}: expected 400, got {resp.status_code}"
    body = resp.json()
    assert set(body) == {"detail"}, f"{case}: body must be exactly {{'detail'}}: {sorted(body)}"
    assert isinstance(body["detail"], str) and body["detail"]
    # Nothing partially inserted.
    count = (
        service.table("products")
        .select("id", count="exact")
        .eq("name", payload["name"])
        .limit(1)
        .execute()
        .count
    )
    assert count == 0, f"{case}: rejected create must not leave a row behind"


@pytest.mark.parametrize("missing", ["name", "categorySlug", "price", "stock"])
def test_create_missing_required_field_422(
    client, aarav_token, sell_category, missing,
):
    payload = qa_listing_payload(sell_category)
    del payload[missing]
    resp = client.post(PRODUCTS, json=payload, headers=bearer(aarav_token))
    assert resp.status_code == 422, (
        f"missing {missing} must be a 422 validation error, got {resp.status_code}"
    )


@pytest.mark.parametrize(
    "price,stock",
    [(0.01, 1), (100000, 999)],
    ids=["price-min-stock-min", "price-max-stock-max"],
)
def test_create_boundary_price_and_stock_accepted(
    client, aarav_token, service, qa_listings, sell_category, price, stock,
):
    body = create_listing(
        client, aarav_token, qa_listings, sell_category, price=price, stock=stock,
    )
    assert body["price"] == price
    assert body["stock"] == stock
    row = db_product(service, body["id"])
    assert float(row["price"]) == price
    assert row["stock"] == stock


def test_create_text_limits_boundary_accepted(
    client, aarav_token, service, qa_listings, sell_category,
):
    name_120 = ("QA T4 " + "n" * 115)[:120]
    assert len(name_120) == 120
    body = create_listing(
        client, aarav_token, qa_listings, sell_category,
        name=name_120, description="d" * 2000,
    )
    assert body["name"] == name_120
    assert len(body["description"]) == 2000
    row = db_product(service, body["id"])
    assert row["name"] == name_120
    assert len(row["description"]) == 2000


# ============================================================================
# 3. GET /api/my/listings
# ============================================================================

def test_my_listings_is_exactly_the_callers_rows(
    client, aarav_token, aarav_id, service, qa_listings, sell_category,
):
    created = create_listing(client, aarav_token, qa_listings, sell_category)

    resp = client.get(MY_LISTINGS, headers=bearer(aarav_token))
    assert resp.status_code == 200
    rows = resp.json()
    api_ids = {row["id"] for row in rows}

    db_ids = {
        row["id"]
        for row in service.table("products")
        .select("id")
        .eq("seller_id", aarav_id)
        .execute()
        .data
    }
    assert api_ids == db_ids, (
        "/my/listings must return exactly the caller's rows — "
        f"missing={sorted(db_ids - api_ids)} extra={sorted(api_ids - db_ids)}"
    )
    assert created["id"] in api_ids

    for row in rows:
        assert_listing_shape(row, discounted=True)  # viewCount present everywhere


def test_my_listings_includes_sold_and_zero_stock(
    client, aarav_token, service, qa_listings, sell_category,
):
    sold = create_listing(client, aarav_token, qa_listings, sell_category)
    sold_out = create_listing(client, aarav_token, qa_listings, sell_category)

    resp = client.patch(
        listing_url(sold["id"]), json={"isSold": True}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 200
    resp = client.patch(
        listing_url(sold_out["id"]), json={"stock": 0}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 200

    try:
        rows = client.get(MY_LISTINGS, headers=bearer(aarav_token)).json()
        ids = {row["id"] for row in rows}
        assert sold["id"] in ids, "marked-sold listing must stay in /my/listings (FR-16)"
        assert sold_out["id"] in ids, "zero-stock listing must stay in /my/listings (FR-16)"
    finally:
        # Restore (then teardown hard-deletes both).
        client.patch(
            listing_url(sold["id"]), json={"isSold": False}, headers=bearer(aarav_token),
        )
        client.patch(
            listing_url(sold_out["id"]), json={"stock": 3}, headers=bearer(aarav_token),
        )


# ============================================================================
# 4. PATCH /api/products/{id} — ownership + edits (FR-15)
# ============================================================================

def test_patch_non_owner_403_and_no_mutation(
    client, aarav_token, priya_token, priya_id, service, qa_listings, sell_category,
):
    created = create_listing(client, aarav_token, qa_listings, sell_category, price=31.0)

    resp = client.patch(
        listing_url(created["id"]), json={"price": 1.0}, headers=bearer(priya_token),
    )
    assert resp.status_code == 403, f"non-owner PATCH must be 403, got {resp.status_code}"
    assert set(resp.json()) == {"detail"}
    assert float(db_product(service, created["id"])["price"]) == 31.0, (
        "rejected PATCH must not mutate the row"
    )

    # Ownership is enforced on pre-existing seeded rows too, not just QA rows.
    candidates = (
        service.table("products")
        .select("id,price,seller_id,name")
        .neq("seller_id", priya_id)
        .limit(50)
        .execute()
        .data
    )
    seeded = next(
        row for row in candidates if not row["name"].startswith("QA T4")
    )  # a genuine seeded row, never a QA-created one
    resp = client.patch(
        listing_url(seeded["id"]), json={"price": 1.0}, headers=bearer(priya_token),
    )
    assert resp.status_code == 403
    row = db_product(service, seeded["id"])
    assert float(row["price"]) == float(seeded["price"]), "seeded product must be untouched"


def test_patch_owner_updates_reflected_in_db(
    client, aarav_token, service, qa_listings, sell_category,
):
    created = create_listing(
        client, aarav_token, qa_listings, sell_category, price=30.0, stock=4,
    )

    resp = client.patch(
        listing_url(created["id"]),
        json={"price": 77.77, "stock": 12, "brand": "QA Edited"},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert_product_shape(body, discounted=True)
    assert body["price"] == 77.77
    assert body["stock"] == 12
    assert body["brand"] == "QA Edited"

    row = db_product(service, created["id"])
    assert float(row["price"]) == 77.77
    assert row["stock"] == 12
    assert row["brand"] == "QA Edited"

    # Partial patch: other fields survive.
    resp = client.patch(
        listing_url(created["id"]), json={"stock": 9}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["stock"] == 9
    assert body["price"] == 77.77
    assert body["brand"] == "QA Edited"


def test_patch_empty_object_is_a_noop(client, aarav_token, service, qa_listings, sell_category):
    created = create_listing(client, aarav_token, qa_listings, sell_category, price=12.0)
    resp = client.patch(listing_url(created["id"]), json={}, headers=bearer(aarav_token))
    assert resp.status_code == 200
    assert resp.json()["price"] == 12.0
    assert float(db_product(service, created["id"])["price"]) == 12.0


def test_patch_stock_to_zero_allowed_then_hidden_from_grid(
    client, aarav_token, service, qa_listings, sell_category,
):
    created = create_listing(client, aarav_token, qa_listings, sell_category)
    resp = client.patch(
        listing_url(created["id"]), json={"stock": 0}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 200
    assert resp.json()["stock"] == 0
    assert db_product(service, created["id"])["stock"] == 0

    # FR-16: zero-stock is hidden from the grid but visible to the seller.
    assert search_products(client, created["name"])["items"] == []
    mine = client.get(MY_LISTINGS, headers=bearer(aarav_token)).json()
    assert created["id"] in {row["id"] for row in mine}


def test_patch_is_sold_hides_from_grid_and_feed_then_restores(
    client, aarav_token, service, qa_listings, sell_category,
):
    created = create_listing(client, aarav_token, qa_listings, sell_category)
    assert created["id"] in feed_product_ids(client, aarav_token)

    resp = client.patch(
        listing_url(created["id"]), json={"isSold": True}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 200
    # isSold must never leak into the camelCase payload (frontend Product shape).
    assert_product_shape(resp.json(), discounted=True)
    assert db_product(service, created["id"])["is_sold"] is True

    try:
        assert search_products(client, created["name"])["items"] == [], (
            "marked-sold listing must disappear from /products (FR-16)"
        )
        assert created["id"] not in feed_product_ids(client, aarav_token), (
            "marked-sold listing must disappear from the feed (FR-16)"
        )
        mine = client.get(MY_LISTINGS, headers=bearer(aarav_token)).json()
        assert created["id"] in {row["id"] for row in mine}, (
            "marked-sold listing must stay in /my/listings (FR-16)"
        )
    finally:
        restore = client.patch(
            listing_url(created["id"]), json={"isSold": False}, headers=bearer(aarav_token),
        )
        assert restore.status_code == 200

    # Restored: visible again (teardown will hard-delete it afterwards).
    assert search_products(client, created["name"])["total"] == 1
    assert db_product(service, created["id"])["is_sold"] is False


def test_patch_unknown_id_404(client, aarav_token):
    resp = client.patch(
        listing_url(str(uuid.uuid4())), json={"price": 5}, headers=bearer(aarav_token),
    )
    assert resp.status_code == 404


def test_patch_malformed_id_404_not_500(client, aarav_token, lenient_client):
    # NB: no empty-string case — Starlette redirects trailing-slash paths, so
    # "" exercises routing, not the ownership lookup.
    for bad_id in ["not-a-uuid", "12345"]:
        resp = lenient_client.patch(
            listing_url(bad_id), json={"price": 5}, headers=bearer(aarav_token),
        )
        assert resp.status_code == 404, (
            f"malformed id {bad_id!r} must 404, got {resp.status_code}"
        )


def test_patch_validation_matrix_400_and_no_mutation(
    client, aarav_token, service, qa_listings, sell_category,
):
    created = create_listing(
        client, aarav_token, qa_listings, sell_category, price=50.0, stock=5,
    )
    bad_patches = [
        {"price": 100001},
        {"price": 0},
        {"stock": 1000},
        {"stock": -1},
        {"name": "   "},
        {"name": "x" * 121},
        {"description": "d" * 2001},
    ]
    for patch in bad_patches:
        resp = client.patch(
            listing_url(created["id"]), json=patch, headers=bearer(aarav_token),
        )
        assert resp.status_code == 400, f"patch {patch} must be 400, got {resp.status_code}"
        assert set(resp.json()) == {"detail"}

    row = db_product(service, created["id"])
    assert float(row["price"]) == 50.0 and row["stock"] == 5, (
        "every rejected PATCH must leave the row untouched"
    )


# ============================================================================
# 5. DELETE /api/products/{id} — ownership + order-history safety (FR-15)
# ============================================================================

def test_delete_non_owner_403(client, aarav_token, priya_token, service, qa_listings, sell_category):
    created = create_listing(client, aarav_token, qa_listings, sell_category)
    resp = client.delete(listing_url(created["id"]), headers=bearer(priya_token))
    assert resp.status_code == 403, f"non-owner DELETE must be 403, got {resp.status_code}"
    assert set(resp.json()) == {"detail"}
    assert db_product(service, created["id"]) is not None, "403 DELETE must not delete"


def test_delete_owner_roundtrip_and_visibility(
    client, aarav_token, service, qa_listings, sell_category,
):
    created = create_listing(client, aarav_token, qa_listings, sell_category)
    pid = created["id"]
    assert pid in feed_product_ids(client, aarav_token)

    resp = client.delete(listing_url(pid), headers=bearer(aarav_token))
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"ok": True}, f"DELETE must return exactly {{'ok': true}}, got {body}"

    assert client.get(listing_url(pid)).status_code == 404
    assert client.patch(
        listing_url(pid), json={"price": 1}, headers=bearer(aarav_token)
    ).status_code == 404
    assert client.delete(listing_url(pid), headers=bearer(aarav_token)).status_code == 404

    assert search_products(client, created["name"])["items"] == []
    assert pid not in feed_product_ids(client, aarav_token)
    assert db_product(service, pid) is None
    qa_listings.remove(pid)  # already gone — don't double-delete in teardown


def test_delete_malformed_id_404_not_500(client, aarav_token, lenient_client):
    for bad_id in ["not-a-uuid", "12345"]:
        resp = lenient_client.delete(listing_url(bad_id), headers=bearer(aarav_token))
        assert resp.status_code == 404, (
            f"malformed id {bad_id!r} must 404, got {resp.status_code}"
        )


def test_delete_preserves_order_history_with_null_product_id(
    client, aarav_token, priya_id, service, qa_listings, sell_category,
):
    """specs/03: hard delete is safe — order_items.product_id is ON DELETE SET NULL."""
    created = create_listing(
        client, aarav_token, qa_listings, sell_category, price=15.0, stock=5,
    )
    pid = created["id"]

    order = (
        service.table("orders")
        .insert({
            "buyer_id": priya_id,
            "status": "Processing",
            "subtotal": 15,
            "discount_amount": 0,
            "delivery_charge": 0,
            "total": 15,
            "payment_method": "Cash on Delivery",
            "shipping_address": "QA T4 order-history probe",
        })
        .execute()
        .data[0]
    )
    item = (
        service.table("order_items")
        .insert({
            "order_id": order["id"],
            "product_id": pid,
            "name": "QA T4 historical item",
            "image": "",
            "unit_price": 15,
            "quantity": 1,
        })
        .execute()
        .data[0]
    )
    try:
        assert item["product_id"] == pid, "fixture order_item must reference the product"
        resp = client.delete(listing_url(pid), headers=bearer(aarav_token))
        assert resp.status_code == 200

        rows = (
            service.table("order_items")
            .select("id,product_id,order_id,name,unit_price,quantity")
            .eq("id", item["id"])
            .execute()
            .data
        )
        assert len(rows) == 1, "historical order_item must survive the product delete"
        assert rows[0]["product_id"] is None, (
            "order_items.product_id must be NULL'd by ON DELETE SET NULL"
        )
        assert rows[0]["order_id"] == order["id"]
        assert rows[0]["name"] == "QA T4 historical item"
        assert float(rows[0]["unit_price"]) == 15.0 and rows[0]["quantity"] == 1

        order_rows = (
            service.table("orders").select("id").eq("id", order["id"]).execute().data
        )
        assert len(order_rows) == 1, "the historical order itself must survive"
        qa_listings.remove(pid)  # deleted inside the try — skip teardown delete
    finally:
        service.table("order_items").delete().eq("id", item["id"]).execute()
        service.table("orders").delete().eq("id", order["id"]).execute()


# ============================================================================
# 6. POST /api/uploads/image — auth, types, size, public URL (specs/03)
# ============================================================================

def test_upload_requires_auth(client):
    resp = client.post(UPLOADS, files={"file": ("qa.png", PNG_1X1, "image/png")})
    assert resp.status_code == 401, f"anonymous upload must be 401, got {resp.status_code}"
    assert "url" not in resp.json()


def test_upload_png_returns_public_url_that_serves_bytes(
    client, aarav_token, aarav_id, qa_uploads,
):
    resp = client.post(
        UPLOADS, files={"file": ("qa.png", PNG_1X1, "image/png")},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200, f"PNG upload -> {resp.status_code}: {resp.json()}"
    body = resp.json()
    assert set(body) == {"url"}

    path = storage_path_from_url(body["url"])
    qa_uploads.append(path)
    assert path.startswith(f"{aarav_id}/"), (
        f"object must live under the uploader's folder, got shape {path.split('/')[0]!r}"
    )
    assert path.endswith(".png")

    served = httpx.get(body["url"], timeout=30)
    assert served.status_code == 200, "public bucket must serve the object anonymously"
    assert served.content == PNG_1X1


@pytest.mark.parametrize(
    "filename,data,content_type,ext",
    [
        ("qa.jpg", JPEG_MINIMAL, "image/jpeg", ".jpg"),
        ("qa.webp", WEBP_MINIMAL, "image/webp", ".webp"),
        ("qa-upper.PNG", PNG_1X1, "IMAGE/PNG", ".png"),  # case-insensitive type
        ("qa-charset.png", PNG_1X1, "image/png; charset=binary", ".png"),
    ],
    ids=["jpeg", "webp", "uppercase-type", "type-with-params"],
)
def test_upload_accepted_types(
    client, aarav_token, qa_uploads, filename, data, content_type, ext,
):
    resp = client.post(
        UPLOADS, files={"file": (filename, data, content_type)},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200, (
        f"{content_type} upload -> {resp.status_code}: {resp.json()}"
    )
    path = storage_path_from_url(resp.json()["url"])
    qa_uploads.append(path)
    assert path.endswith(ext)
    served = httpx.get(resp.json()["url"], timeout=30)
    assert served.status_code == 200


@pytest.mark.parametrize(
    "filename,data,content_type",
    [
        ("qa.txt", b"just text, not an image", "text/plain"),
        ("big.png", b"\x89PNG" + b"0" * OVER_LIMIT_BYTES, "image/png"),
        ("empty.png", b"", "image/png"),
        ("undeclared.bin", PNG_1X1, "application/octet-stream"),
    ],
    ids=["text-plain", "over-5mb", "empty-file", "undeclared-type"],
)
def test_upload_rejections_400(client, aarav_token, filename, data, content_type):
    resp = client.post(
        UPLOADS, files={"file": (filename, data, content_type)},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 400, (
        f"{filename} upload must be rejected with 400, got {resp.status_code}"
    )
    body = resp.json()
    assert set(body) == {"detail"}, f"rejection body must be exactly {{'detail'}}: {sorted(body)}"
    assert "url" not in body, "a rejected upload must not return a URL"


# ============================================================================
# 7. Ownership integrity — two sellers, zero cross-access
# ============================================================================

def test_two_sellers_cannot_touch_each_others_listings(
    client, aarav_token, priya_token, aarav_id, priya_id, service,
    qa_listings, sell_category,
):
    a_listing = create_listing(
        client, aarav_token, qa_listings, sell_category, price=21.0,
    )
    p_listing = create_listing(
        client, priya_token, qa_listings, sell_category, price=22.0,
    )
    a_pid, p_pid = a_listing["id"], p_listing["id"]

    # Neither can PATCH or DELETE the other's listing.
    assert client.patch(
        listing_url(a_pid), json={"price": 1}, headers=bearer(priya_token),
    ).status_code == 403
    assert client.delete(listing_url(a_pid), headers=bearer(priya_token)).status_code == 403
    assert client.patch(
        listing_url(p_pid), json={"price": 1}, headers=bearer(aarav_token),
    ).status_code == 403
    assert client.delete(listing_url(p_pid), headers=bearer(aarav_token)).status_code == 403

    # Both rows still exist, untouched.
    assert float(db_product(service, a_pid)["price"]) == 21.0
    assert float(db_product(service, p_pid)["price"]) == 22.0

    # /my/listings is owner-scoped: full-set equality against the DB per seller.
    for token, own_id, own_pid, other_pid, discounted in [
        (aarav_token, aarav_id, a_pid, p_pid, True),
        (priya_token, priya_id, p_pid, a_pid, False),
    ]:
        rows = client.get(MY_LISTINGS, headers=bearer(token)).json()
        api_ids = {row["id"] for row in rows}
        db_ids = {
            row["id"]
            for row in service.table("products")
            .select("id")
            .eq("seller_id", own_id)
            .execute()
            .data
        }
        assert api_ids == db_ids, (
            f"/my/listings leaked rows: missing={sorted(db_ids - api_ids)} "
            f"extra={sorted(api_ids - db_ids)}"
        )
        assert own_pid in api_ids and other_pid not in api_ids
        for row in rows:
            assert_listing_shape(row, discounted=discounted)

    # FR-8: aarav (verified) sees discountedPrice, priya (non-verified) does not.
    assert "discountedPrice" in a_listing
    assert "discountedPrice" not in p_listing


# ============================================================================
# 8. Seeded-state pristine check (re-run safety)
# ============================================================================

def test_seeded_products_pristine_after_t4(service, seeded_snapshot):
    # The DB behind this suite is a LIVE shared service (deployed backend) —
    # real usage may add rows. The invariant this check guards: every product
    # present at module start must survive the T4 module untouched.
    rows = service.table("products").select("id,popularity").execute().data
    now = {row["id"]: row["popularity"] for row in rows}
    seeded = seeded_snapshot["popularity"]
    missing = [pid for pid in seeded if pid not in now]
    drifted = [
        (pid, seeded[pid], now[pid])
        for pid in seeded
        if pid in now and now[pid] != seeded[pid]
    ]
    extras = [pid for pid in now if pid not in seeded]
    assert not missing, f"seeded products disappeared: {missing}"
    assert not drifted, (
        "seeded popularity values must be untouched by the T4 tests "
        f"(differences: {drifted})"
    )
    if extras:
        print(f"note: {len(extras)} non-seeded product(s) present from live usage")
