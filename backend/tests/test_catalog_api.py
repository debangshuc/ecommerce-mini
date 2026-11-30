"""Adversarial API tests for the T3a catalog slice: /categories, /products
(list/filters/sort/paging), /products/{id} (detail + view tracking) and
/products/{id}/similar (FR-7–FR-13, FR-16, FR-26; specs/03 Catalog section).

Additive QA slice — no existing test file or production code is modified.

Ground rules honoured here:
- Everything runs through the in-process TestClient; the dev server on :8000
  is never touched.
- Seeded products/users are never deleted; the two temporary product
  mutations (stock=0, popularity) are restored in ``finally`` blocks.
- product_views rows created by tests are deleted again; created view rows
  are identified by id diff, so pre-existing rows are never touched.
- No secret, token, or .env value is ever printed; assertion messages carry
  status codes and shapes only.
"""

import uuid

import pytest

from t3a_helpers import (  # noqa: F401 — aarav_id/aarav_token/… are fixtures
    CATEGORIES,
    PRODUCTS,
    aarav_id,
    aarav_token,
    assert_product_shape,
    bad_auth_headers,
    bearer,
    db_instock_ids,
    db_seller_product_ids,
    delete_view_rows,
    detail_url,
    expected_discounted_price,
    lenient_client,
    popularity_of,
    priya_token,
    product_by_name,
    set_popularity,
    similar_url,
    view_ids,
    view_target,
)

# Products picked from the seed for targeted scenarios (resolved via the
# service client at test time — never hardcoded uuids).
ZERO_STOCK_TARGET_NAME = "Colour Sticky Notes Pack (400 Sheets)"  # sticky-notes
SELF_BYPASS_TARGET_NAME = "Pilot V5 Hi-Tecpoint Pen"  # aarav-owned, pens-pencils


# ------------------------------------------------------------ /api/categories ----

def test_categories_exactly_twelve_with_frontend_shape(client) -> None:
    """Category rows must match the frontend `Category` contract EXACTLY:
    12 rows, exactly the keys {id,name,slug,description,image,accent}."""
    resp = client.get(CATEGORIES)
    assert resp.status_code == 200, f"GET /categories -> {resp.status_code}"
    rows = resp.json()
    assert isinstance(rows, list) and len(rows) == 12, f"expected exactly 12 categories, got {len(rows)}"
    slugs, ids = set(), set()
    for row in rows:
        assert set(row) == {
            "id", "name", "slug", "description", "image", "accent",
        }, f"category payload keys deviate from frontend Category shape: {sorted(row)}"
        assert all(isinstance(row[k], str) and row[k] for k in row), f"non-string category field: {row['slug']}"
        assert row["accent"] in {"lavender", "sky", "peach", "mint"}, f"unknown accent: {row['accent']}"
        slugs.add(row["slug"])
        ids.add(row["id"])
    assert len(slugs) == 12 and len(ids) == 12, "category slugs/ids must be unique"


# -------------------------------------------------------- /api/products list ----

def test_products_anonymous_shape_total_and_freshness(client, service) -> None:
    """Anonymous list: camelCase-only payloads, NO discountedPrice (FR-8),
    and every listed item is in-stock AND not sold (FR-16 ruling)."""
    resp = client.get(PRODUCTS, params={"limit": 100})
    assert resp.status_code == 200, f"GET /products -> {resp.status_code}"
    body = resp.json()
    assert set(body) == {"items", "total"}, f"list body keys must be exactly items/total: {sorted(body)}"
    assert body["total"] >= 28, f"seeded catalog has 28 products, total={body['total']}"
    assert len(body["items"]) == min(body["total"], 100)

    listed_ids = {item["id"] for item in body["items"]}
    assert len(listed_ids) == len(body["items"]), "duplicate product ids in list"
    assert listed_ids <= db_instock_ids(service), (
        "FR-16 ruling: sold or zero-stock products must never be listed"
    )
    for item in body["items"]:
        assert_product_shape(item, discounted=False)
        assert item["stock"] > 0, f"zero-stock item listed: {item['id']}"


def test_products_verified_student_discount_on_every_item(client, aarav_token) -> None:
    """FR-8/FR-9: verified requester gets discountedPrice on EVERY item,
    exactly roundHalfUp(price x 0.9) and never above price."""
    resp = client.get(PRODUCTS, params={"limit": 100}, headers=bearer(aarav_token))
    assert resp.status_code == 200, f"GET /products (aarav) -> {resp.status_code}"
    body = resp.json()
    assert body["items"], "catalog must not be empty"
    for item in body["items"]:
        assert_product_shape(item, discounted=True)
        expected = expected_discounted_price(item["price"])
        assert item["discountedPrice"] == expected, (
            f"discountedPrice {item['discountedPrice']} != roundHalfUp({item['price']} x 0.9) "
            f"== {expected} for product {item['id']}"
        )


def test_products_nonverified_student_gets_no_discount(client, priya_token) -> None:
    """FR-8: a confirmed but NON-allowlisted requester is not student-verified
    and must never see discountedPrice."""
    resp = client.get(PRODUCTS, params={"limit": 100}, headers=bearer(priya_token))
    assert resp.status_code == 200, f"GET /products (priya) -> {resp.status_code}"
    for item in resp.json()["items"]:
        assert_product_shape(item, discounted=False)


def test_filter_category_notebooks(client, service) -> None:
    resp = client.get(PRODUCTS, params={"category": "notebooks", "limit": 100})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"], "notebooks category must not be empty in the seed"
    assert {item["category"] for item in body["items"]} == {"notebooks"}
    expected = {
        row["id"] for row in service.table("products").select("id")
        .eq("category_slug", "notebooks").execute().data
    } & db_instock_ids(service)
    assert {item["id"] for item in body["items"]} == expected
    assert body["total"] == len(expected)


def test_filter_unknown_category_empty(client) -> None:
    resp = client.get(PRODUCTS, params={"category": "no-such-category", "limit": 100})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == [] and body["total"] == 0


def test_filter_q_casio_matches_exactly_the_two_casios(client, service) -> None:
    casio_ids = {
        row["id"] for row in service.table("products").select("id,name")
        .ilike("name", "%casio%").execute().data
    }
    assert len(casio_ids) == 2, "seed must contain exactly two Casio calculators"
    resp = client.get(PRODUCTS, params={"q": "casio", "limit": 100})
    assert resp.status_code == 200
    body = resp.json()
    assert {item["id"] for item in body["items"]} == casio_ids
    assert body["total"] == 2


def test_filter_q_percent_injection_safe(client) -> None:
    """A '%' inside q must not turn the filter into a match-everything
    wildcard (PostgREST ilike injection attempt)."""
    baseline = client.get(PRODUCTS, params={"limit": 100}).json()["total"]
    resp = client.get(PRODUCTS, params={"q": "cas%io", "limit": 100})
    assert resp.status_code == 200, f"q with % must not error -> {resp.status_code}"
    body = resp.json()
    assert isinstance(body["items"], list)
    assert body["total"] < baseline, (
        f"'cas%io' matched everything ({body['total']}/{baseline}) — wildcard not neutralised"
    )


def test_filter_q_no_match_empty_ok(client) -> None:
    resp = client.get(PRODUCTS, params={"q": "zzz-no-such-product"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == [] and body["total"] == 0


def test_filter_seller_id_self_lists_only_own_products(client, service, aarav_token, aarav_id) -> None:
    resp = client.get(
        PRODUCTS,
        params={"seller_id": aarav_id, "limit": 100},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200, f"seller_id=self -> {resp.status_code}"
    body = resp.json()
    expected = db_seller_product_ids(service, aarav_id)
    assert body["total"] == len(expected)
    assert {item["id"] for item in body["items"]} == expected, (
        "seller_id=self must list exactly the requester's own products"
    )


def test_filter_seller_id_anonymous_still_scoped(client, service, aarav_id) -> None:
    """Without auth the seller filter still scopes to that seller's in-stock,
    not-sold items (and grants no self-bypass)."""
    resp = client.get(PRODUCTS, params={"seller_id": aarav_id, "limit": 100})
    assert resp.status_code == 200
    assert {item["id"] for item in resp.json()["items"]} == (
        db_seller_product_ids(service, aarav_id) & db_instock_ids(service)
    )


def test_seller_self_bypass_shows_zero_stock_own_product(client, service, aarav_token, aarav_id) -> None:
    """specs/03: 'Excludes isSold and zero-stock unless seller_id = self'."""
    target = product_by_name(service, SELF_BYPASS_TARGET_NAME)
    assert target["seller_id"] == aarav_id, "self-bypass target must be aarav-owned"
    pid = target["id"]
    original_stock = target["stock"]
    try:
        service.table("products").update({"stock": 0}).eq("id", pid).execute()
        mine = client.get(
            PRODUCTS, params={"seller_id": aarav_id, "limit": 100}, headers=bearer(aarav_token)
        ).json()
        assert pid in {item["id"] for item in mine["items"]}, (
            "seller browsing own items must still see their zero-stock product"
        )
        grid = client.get(PRODUCTS, params={"limit": 100}).json()
        assert pid not in {item["id"] for item in grid["items"]}, (
            "zero-stock product must stay hidden from the anonymous grid (FR-16)"
        )
    finally:
        service.table("products").update({"stock": original_stock}).eq("id", pid).execute()


# -------------------------------------------------------------------- sorting ----

def test_sort_price_asc_then_desc(client) -> None:
    asc = client.get(PRODUCTS, params={"sort": "price-asc", "limit": 100}).json()["items"]
    desc = client.get(PRODUCTS, params={"sort": "price-desc", "limit": 100}).json()["items"]
    assert asc and desc
    asc_prices = [item["price"] for item in asc]
    desc_prices = [item["price"] for item in desc]
    assert asc_prices == sorted(asc_prices), "price-asc must be non-decreasing"
    assert desc_prices == sorted(desc_prices, reverse=True), "price-desc must be non-increasing"
    assert asc_prices[0] == min(asc_prices) and desc_prices[0] == max(desc_prices)


def test_sort_name_asc_case_insensitive_collation(client) -> None:
    names = [
        item["name"]
        for item in client.get(PRODUCTS, params={"sort": "name-asc", "limit": 100}).json()["items"]
    ]
    assert names, "name-asc returned nothing"
    assert names == sorted(names, key=str.lower), (
        "name-asc must follow DB collation (case-insensitive here): "
        f"got {names[:5]}..., expected {sorted(names, key=str.lower)[:5]}..."
    )


def test_default_sort_is_popularity_desc(client) -> None:
    pops = [
        item["popularity"]
        for item in client.get(PRODUCTS, params={"limit": 100}).json()["items"]
    ]
    assert pops == sorted(pops, reverse=True), "default sort must be popularity descending"


@pytest.mark.parametrize("bad", ["price-up", "name-desc", "popularity; DROP TABLE products"])
def test_invalid_sort_400(client, bad) -> None:
    resp = client.get(PRODUCTS, params={"sort": bad})
    assert resp.status_code == 400, f"sort={bad!r} -> {resp.status_code}"
    assert "sort" in resp.json()["detail"].lower()


@pytest.mark.parametrize("bad", ["sold-only", "in_stock", "ALL;x"])
def test_invalid_availability_400(client, bad) -> None:
    resp = client.get(PRODUCTS, params={"availability": bad})
    assert resp.status_code == 400, f"availability={bad!r} -> {resp.status_code}"
    assert "availability" in resp.json()["detail"].lower()


def test_valid_availability_all_accepted(client) -> None:
    """'all' vs 'in-stock' are API-compatible and behave identically (FR-16
    ruling: sold/zero-stock never listed either way)."""
    all_items = client.get(PRODUCTS, params={"availability": "all", "limit": 100}).json()
    in_stock = client.get(PRODUCTS, params={"availability": "in-stock", "limit": 100}).json()
    assert all_items["total"] == in_stock["total"]
    assert {i["id"] for i in all_items["items"]} == {i["id"] for i in in_stock["items"]}


# -------------------------------------------------------------------- paging ----

def test_limit_offset_paging_stable_total(client) -> None:
    full = client.get(PRODUCTS, params={"limit": 100}).json()
    full_ids = [item["id"] for item in full["items"]]
    page1 = client.get(PRODUCTS, params={"limit": 5, "offset": 0}).json()
    page2 = client.get(PRODUCTS, params={"limit": 5, "offset": 5}).json()
    assert len(page1["items"]) == 5 and len(page2["items"]) == 5
    assert page1["total"] == page2["total"] == full["total"], "total must be stable across pages"
    assert [i["id"] for i in page1["items"]] == full_ids[:5]
    assert [i["id"] for i in page2["items"]] == full_ids[5:10]
    p1_ids = {i["id"] for i in page1["items"]}
    p2_ids = {i["id"] for i in page2["items"]}
    assert not p1_ids & p2_ids, "pages must not overlap"


@pytest.mark.xfail(
    strict=False,
    reason="BUG: offset past the end of the result set (offset >= total with limit > 0) "
    "makes PostgREST raise PGRST103 'Requested range not satisfiable', which "
    "list_products() does not map -> 500 Internal Server Error. A benign paging "
    "request must return 200 with an empty items page (specs/03: limit/offset params).",
)
def test_offset_beyond_total_returns_empty_page(lenient_client) -> None:
    full_total = lenient_client.get(PRODUCTS, params={"limit": 100}).json()["total"]
    resp = lenient_client.get(PRODUCTS, params={"limit": 5, "offset": full_total + 10})
    assert resp.status_code == 200, f"offset beyond total -> {resp.status_code}"
    body = resp.json()
    assert body["items"] == [] and body["total"] == full_total


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_paging_bounds_rejected_as_client_error(client, params) -> None:
    resp = client.get(PRODUCTS, params=params)
    assert resp.status_code in (400, 422), (
        f"out-of-bounds paging {params} must be a 4xx client error, got {resp.status_code}"
    )


# ------------------------------------------------------------------- detail ----

def test_detail_anonymous_no_discount_no_view_recorded(client, service, view_target, aarav_id) -> None:
    pid = view_target["id"]
    before = view_ids(service, aarav_id, pid)
    resp = client.get(detail_url(pid))
    assert resp.status_code == 200, f"anonymous detail -> {resp.status_code}"
    item = resp.json()
    assert_product_shape(item, discounted=False)
    assert item["id"] == pid
    assert view_ids(service, aarav_id, pid) == before, (
        "anonymous detail must NOT record a product view (FR-11 is authed-only)"
    )


def test_detail_authed_records_view_and_popularity_plus_one(
    client, service, view_target, aarav_token, aarav_id
) -> None:
    pid = view_target["id"]
    before_ids = view_ids(service, aarav_id, pid)
    before_pop = popularity_of(service, pid)
    try:
        resp = client.get(detail_url(pid), headers=bearer(aarav_token))
        assert resp.status_code == 200, f"authed detail -> {resp.status_code}"
        item = resp.json()
        assert_product_shape(item, discounted=True)
        assert item["discountedPrice"] == expected_discounted_price(item["price"])
        after_ids = view_ids(service, aarav_id, pid)
        assert len(after_ids - before_ids) == 1, (
            f"exactly one product_views row must be added (before={len(before_ids)}, "
            f"after={len(after_ids)})"
        )
        after_pop = popularity_of(service, pid)
        assert after_pop == before_pop + 1, (
            f"FR-26: popularity must be atomically +1 per authed view "
            f"({before_pop} -> {after_pop})"
        )
    finally:
        # cleanup: drop exactly the view row(s) this test created + restore popularity
        delete_view_rows(service, view_ids(service, aarav_id, pid) - before_ids)
        set_popularity(service, pid, before_pop)


@pytest.mark.xfail(
    strict=False,
    reason="MINOR BUG: the detail payload is serialized from the row fetched BEFORE "
    "record_product_view() runs (app/api/catalog.py product_detail), so the response's "
    "popularity lags the DB by one view — payload says N, the row now has N+1. "
    "DB state is correct; only the response body is stale.",
)
def test_detail_payload_popularity_reflects_the_view_bump(
    client, service, view_target, aarav_token, aarav_id
) -> None:
    pid = view_target["id"]
    before_ids = view_ids(service, aarav_id, pid)
    before_pop = popularity_of(service, pid)
    try:
        resp = client.get(detail_url(pid), headers=bearer(aarav_token))
        assert resp.status_code == 200
        assert resp.json()["popularity"] == popularity_of(service, pid), (
            "response popularity must match the DB row after the view was recorded"
        )
    finally:
        delete_view_rows(service, view_ids(service, aarav_id, pid) - before_ids)
        set_popularity(service, pid, before_pop)


def test_detail_unknown_uuid_404(client) -> None:
    resp = client.get(detail_url(str(uuid.uuid4())))
    assert resp.status_code == 404, f"unknown uuid detail -> {resp.status_code}"
    assert "detail" in resp.json()


@pytest.mark.xfail(
    strict=False,
    reason="BUG: a non-uuid product id reaches PostgREST unvalidated "
    "(get_product_row eq('id', 'not-a-uuid')) and the raised APIError is unmapped -> "
    "500 Internal Server Error; specs/03 conventions require 404-missing (or at worst "
    "400-validation), never 500.",
)
def test_detail_malformed_id_is_client_error_not_500(lenient_client) -> None:
    """A non-uuid product id must map to the spec's 404-missing (or at worst
    400-validation) contract — never an unhandled 500."""
    resp = lenient_client.get(detail_url("not-a-uuid"))
    assert resp.status_code in (400, 404), (
        f"malformed product id -> {resp.status_code} (unhandled PostgREST invalid-input "
        f"error leaking as 500)"
    )


def test_detail_zero_stock_still_returned(client, service) -> None:
    """FR-16: zero-stock products stay reachable via detail (grid hides them)."""
    target = product_by_name(service, ZERO_STOCK_TARGET_NAME)
    pid = target["id"]
    original_stock = target["stock"]
    baseline = client.get(PRODUCTS, params={"limit": 100}).json()["total"]
    try:
        service.table("products").update({"stock": 0}).eq("id", pid).execute()
        grid = client.get(PRODUCTS, params={"limit": 100}).json()
        assert pid not in {item["id"] for item in grid["items"]}, "zero-stock must vanish from the grid"
        assert grid["total"] == baseline - 1
        resp = client.get(detail_url(pid))
        assert resp.status_code == 200, f"zero-stock detail -> {resp.status_code}"
        assert resp.json()["stock"] == 0
    finally:
        service.table("products").update({"stock": original_stock}).eq("id", pid).execute()


# ------------------------------------------------------------------ similar ----

def test_similar_same_category_popularity_ordered(client, service, view_target) -> None:
    pid = view_target["id"]
    resp = client.get(similar_url(pid))
    assert resp.status_code == 200, f"similar -> {resp.status_code}"
    items = resp.json()
    assert isinstance(items, list) and len(items) <= 8, f"FR-12: at most 8 similar items, got {len(items)}"
    category_ids = {
        row["id"] for row in service.table("products").select("id")
        .eq("category_slug", view_target["category_slug"]).execute().data
    }
    for item in items:
        assert_product_shape(item, discounted=False)
        assert item["id"] != pid, "similar must exclude the target product itself"
        assert item["id"] in category_ids, "similar items must share the target's category"
    pops = [item["popularity"] for item in items]
    assert pops == sorted(pops, reverse=True), f"similar must be popularity-descending, got {pops}"


def test_similar_authed_items_carry_discount(client, view_target, aarav_token) -> None:
    resp = client.get(similar_url(view_target["id"]), headers=bearer(aarav_token))
    assert resp.status_code == 200
    for item in resp.json():
        assert_product_shape(item, discounted=True)


def test_similar_unknown_uuid_404(client) -> None:
    resp = client.get(similar_url(str(uuid.uuid4())))
    assert resp.status_code == 404, f"similar for unknown uuid -> {resp.status_code}"


@pytest.mark.xfail(
    strict=False,
    reason="BUG: same unhandled-PostgREST-error class as the detail route — "
    "similar_products eq('id', 'not-a-uuid') leaks a 500 instead of 404.",
)
def test_similar_malformed_id_is_client_error_not_500(lenient_client) -> None:
    resp = lenient_client.get(similar_url("not-a-uuid"))
    assert resp.status_code in (400, 404), (
        f"malformed id on /similar -> {resp.status_code} (unhandled PostgREST error leaking as 500)"
    )


# ------------------------------------------------------- optional-auth abuse ----

def test_products_with_bad_tokens_behave_anonymous(client, bad_auth_headers) -> None:
    """specs/03 conventions: invalid/expired/empty bearer on /products is
    anonymous — 200, never 401, never discountedPrice."""
    for header in bad_auth_headers:
        resp = client.get(PRODUCTS, params={"limit": 100}, headers={"Authorization": header})
        assert resp.status_code == 200, f"bad token must not 401 -> {resp.status_code}"
        body = resp.json()
        assert body["items"], "anonymous fallback must still list products"
        for item in body["items"]:
            assert "discountedPrice" not in item, "invalid token leaked verified discounts"
            assert_product_shape(item, discounted=False)


def test_detail_with_bad_tokens_no_view_no_discount(
    client, service, view_target, aarav_id, bad_auth_headers
) -> None:
    pid = view_target["id"]
    before = view_ids(service, aarav_id, pid)
    for header in bad_auth_headers:
        resp = client.get(detail_url(pid), headers={"Authorization": header})
        assert resp.status_code == 200, f"bad token must not 401 on detail -> {resp.status_code}"
        assert_product_shape(resp.json(), discounted=False)
    assert view_ids(service, aarav_id, pid) == before, (
        "an unauthenticated/bad-token detail call must never record a view"
    )


def test_similar_with_bad_tokens_behave_anonymous(client, view_target, bad_auth_headers) -> None:
    for header in bad_auth_headers:
        resp = client.get(similar_url(view_target["id"]), headers={"Authorization": header})
        assert resp.status_code == 200, f"bad token must not 401 on similar -> {resp.status_code}"
        for item in resp.json():
            assert_product_shape(item, discounted=False)
