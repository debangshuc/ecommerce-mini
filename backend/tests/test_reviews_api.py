"""Adversarial API tests for the T6 slice: product reviews (specs/03 Reviews
section; FR-20/FR-21; specs/02 reviews table + recompute_product_rating RPC).

Additive QA slice — no existing test file or production code is modified.

Coverage map (task spec):
   1. GET public: no token -> 200; body is exactly {items: [...]}; every item
      is exactly {id, userName, rating, comment, createdAt} (camelCase, no
      snake_case leak, reuse of the forbidden-key pattern); newest-first
      ordering; comment renders as explicit null when absent (not omitted);
      empty-review product -> {items: []}; malformed path id -> 404; a
      well-formed uuid of a missing product -> 404 (xfail — see reason);
      invalid/expired/empty Authorization on GET -> still 200 (optional-auth
      convention, contrasted against POST's 401).
   2. POST auth: 401 missing/garbage/expired token; 404 nonexistent product
      ("Product not found") and malformed id ("Not found"); auth runs before
      path validation (401 wins over 404).
   3. Rating validation: ints 0/6/-1/100 -> 400 with the exact service
      message and no row/no rating change; JSON true/false reach the service
      (Pydantic coerces bool->int) and are rejected by the service's bool
      guard -> 400; "4.5"/"abc"/4.5/null/missing -> client error (Pydantic
      422); numeric-string "4" / integral float 4.0 are silently coerced and
      ACCEPTED (xfail — see reason); boundaries 1 and 5 accepted and stored.
   4. Comment validation: 1001 chars -> 400 exact message; 1000 chars
      accepted; comment is stripped; the 1000 limit applies AFTER stripping
      (1003 raw with trailing spaces -> 1000 stored); whitespace-only ->
      stored as NULL and rendered as explicit null.
   5. FR-20 verified purchase = Delivered order containing the product:
      non-buyer -> 403; buyer whose only order with the product is
      Processing -> 403; Delivered buyer of a DIFFERENT product -> 403 for
      this one; a Processing order flipped to Delivered unlocks the review
      (403 then created) — fully API-created state; validation errors
      precede the buyer/product checks.
   6. FR-21: after a successful review products.rating == ROUND(avg,1) and
      review_count == row count, recomputed independently from the reviews
      table (Decimal ROUND_HALF_UP); a second review by a different user
      updates both again; GET ordering/userName/null-comment verified.
   7. Shape: POST response equals the GET list item for the same review
      EXACTLY; userName is the reviewer's profile full_name.
   8. Cleanup robustness: module presweep tolerates crashed-run leftovers
      (delete-then-assert), and a final pristine test proves every seeded
      product's rating/reviewCount ended exactly where it started AND equals
      the recomputed truth from the reviews table.

PRODUCTION BUGS found by this file (reported, not fixed — QA may only touch
backend/tests/): every test whose request path crosses the broken
verified-purchase lookup is marked xfail(strict=False) with the shared
BLOCKER_REASON below — it will flip to xpass the moment production is fixed.

Cleanup: see t6_helpers.py (qa_reviews tracker + presweep + pristine
snapshot); orders via the T5 qa_orders tracker; listings via the T4
qa_listings tracker under the "QA T6" name namespace. No secret, token, or
.env value is ever printed.
"""

import time
import uuid
from datetime import datetime
from decimal import Decimal

import pytest
from t3a_helpers import (  # noqa: F401 — aarav_id/bad_auth_headers are fixtures
    GARBAGE_BEARER,
    aarav_id,
    bad_auth_headers,
    bearer,
    lenient_client,
    product_by_name,
    service_profile,
)
from t3b_helpers import priya_id, profile_fields  # noqa: F401 — priya_id fixture
from t4_helpers import qa_listings, sell_category  # noqa: F401 — fixtures
from t5_helpers import (
    INLINE_ADDRESS,
    ORDERS,
    ROHAN_EMAIL,
    aarav_token_m,  # noqa: F401 — module-scoped login (GoTrue 429 budget)
    line,
    module_client,  # noqa: F401 — dependency of the module-scoped tokens
    order_payload,
    owned_product,
    priya_token_m,  # noqa: F401 — module-scoped login (GoTrue 429 budget)
    qa_orders,  # noqa: F401 — fixture re-exported for pytest
)
from t6_helpers import (
    CALCULATOR,
    DESK_ORGANISER,
    LISTING_NAME_PREFIX,
    MAX_COMMENT_LENGTH,
    PENCILS,
    PROCESSING_KIT,
    REVIEW_ITEM_KEYS,
    REVIEW_LIST_KEYS,
    SEEDED_SWEEP_PAIRS,
    assert_rating_recomputed,
    assert_review_shape,
    create_qa_listing,
    db_review_rows,
    delivered_order_ids_with_product,
    expected_rating_from_table,
    order_statuses_for_product,
    presweep_t6_leftovers,
    recompute_rating,
    review_payload,
    review_url,
    stored_rating_row,
    t6_pristine,  # noqa: F401 — module presweep + pristine snapshot
    qa_reviews,  # noqa: F401 — fixture re-exported for pytest
)

EMPTY_PRODUCT_NAME = "Wooden Pen Stand"  # seeded; no test ever reviews it


# ------------------------------------------------------- reported (not fixed) ----

BLOCKER_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA) — BLOCKS ALL REVIEW CREATION: "
    "_is_verified_buyer (app/services/reviews.py:66) filters orders by "
    ".eq('user_id', user_id), but the orders buyer column is buyer_id "
    "(schema.sql:77). The query dies with PostgREST 42703 'column "
    "orders.user_id does not exist' for EVERY caller — buyer or not — and the "
    "router's blanket `except APIError` maps it to 503 'Could not save the "
    "review — try again'. Net effect: no review can ever be created through "
    "POST /api/products/{id}/reviews, and the FR-20 403 for non-buyers, the "
    "409 for duplicates, and the FR-21 rating recompute are all unreachable "
    "through the API. T6 acceptance ('non-buyer POST review -> 403; second "
    "review -> 409; rating/reviewCount recomputed') therefore FAILS today. "
    "Fix: filter orders by buyer_id (one word) and let ReviewError/APIError "
    "mapping do the rest; every xfail in this file then flips to xpass."
)

BOOL_TRUE_RATING_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): {'rating': true} must be "
    "rejected (T6 contract: boolean ratings -> 400), but Pydantic's lax mode "
    "coerces JSON true to the genuine int 1 BEFORE the service runs, so "
    "create_review's isinstance(rating, bool) guard never sees a bool and a "
    "review would be CREATED with rating 1. Today this request dies even "
    "earlier with 503 (see BLOCKER_REASON — the broken buyer lookup), so the "
    "guard-holes stay hidden. Fix: strict typing on the schema boundary "
    "(StrictInt / explicit bool exclusion in ReviewCreateRequest)."
)

GET_MISSING_PRODUCT_404_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): GET /api/products/{id}/reviews "
    "answers 200 {'items': []} for a well-formed uuid that matches no product. "
    "list_reviews (app/services/reviews.py) never verifies product existence — "
    "only the POST path does (404 'Product not found') — so the router's "
    "uuid_or_404 on the path param only catches MALFORMED ids. The T6 test "
    "contract expects 404 for a nonexistent product id on GET as well. Fix: "
    "check the products table before listing (as create_review already does)."
)

NUMERIC_STRING_RATING_REASON = (
    "PRODUCTION BUG (reported, not fixed by QA): POST /api/products/{id}/reviews "
    "silently accepts non-int rating JSON. ReviewCreateRequest.rating is a "
    "plain int under Pydantic's lax mode, so {'rating': '4'} and "
    "{'rating': 4.0} are coerced to 4 and a review is CREATED (200) — the "
    "service-level non-int guard in app/services/reviews.py create_review "
    "never fires through the API for these inputs. The T6 test contract "
    "expects a 400 for string/non-int rating. Today these requests die even "
    "earlier with 503 (see BLOCKER_REASON); once that is fixed the coercion "
    "hole remains. Fix: strict int typing on the schema boundary."
)


@pytest.fixture(scope="module")
def rohan_id(service):
    """Seeded rohan profile id (seller of the pencils; no login exists)."""
    return service_profile(service, ROHAN_EMAIL)["id"]


# ================================================= 1. GET — public surface ====

def test_get_reviews_public_no_token_exact_item_shape_and_newest_first(
    client, service, aarav_id, qa_reviews
):
    """Anonymous GET: 200, body exactly {items}, items exactly the review
    item shape, userName = profile full_name, whole list newest-first.

    The row is seeded via the service client because API creation is blocked
    (see BLOCKER_REASON) — the POST-created end-to-end variant is the
    xfail'd shape test below."""
    product = product_by_name(service, CALCULATOR)
    created = qa_reviews.insert_direct(
        product["id"], aarav_id, rating=4, comment="QA T6 public GET shape",
    )

    resp = client.get(review_url(product["id"]))  # no Authorization header
    assert resp.status_code == 200, f"GET reviews (no auth) -> {resp.status_code}"
    body = resp.json()
    assert set(body) == REVIEW_LIST_KEYS, (
        f"list body keys must be exactly items: {sorted(body)}"
    )
    items = body["items"]
    assert isinstance(items, list) and items, "list must be non-empty after a create"

    ours = next((i for i in items if i["id"] == created["id"]), None)
    assert ours is not None, "the review created moments ago must be listed"
    for item in items:
        assert_review_shape(item)
    assert ours["userName"] == profile_fields(service, aarav_id)["full_name"], (
        "userName must come from the embedded profiles(full_name) join"
    )
    assert ours["rating"] == 4
    assert ours["comment"] == "QA T6 public GET shape"

    parsed = [datetime.fromisoformat(i["createdAt"]) for i in items]
    assert parsed == sorted(parsed, reverse=True), (
        "GET must order reviews newest-first (created_at desc)"
    )


def test_get_reviews_product_without_reviews_returns_empty_items(client, service):
    """A real product with zero reviews -> 200 {'items': []} (empty list,
    never null, never 404-by-emptiness)."""
    product = product_by_name(service, EMPTY_PRODUCT_NAME)
    rows = service.table("reviews").select("id").eq("product_id", product["id"]).execute().data
    assert rows == [], (
        f"test premise: {EMPTY_PRODUCT_NAME!r} must have no reviews "
        f"(found {len(rows)} — environmental leftover)"
    )
    resp = client.get(review_url(product["id"]))
    assert resp.status_code == 200, f"GET reviews (empty) -> {resp.status_code}"
    assert resp.json() == {"items": []}, (
        f"empty product must render exactly {{'items': []}}, got {resp.json()}"
    )


def test_get_reviews_comment_absent_renders_as_explicit_null(
    client, service, aarav_id, qa_reviews
):
    """A review stored with NULL comment must surface 'comment': null in the
    GET payload — the key present with a null value, never omitted. (Row
    seeded directly: API creation is blocked, see BLOCKER_REASON.)"""
    product = product_by_name(service, CALCULATOR)
    created = qa_reviews.insert_direct(product["id"], aarav_id, rating=3)

    resp = client.get(review_url(product["id"]))
    assert resp.status_code == 200
    ours = next(i for i in resp.json()["items"] if i["id"] == created["id"])
    assert "comment" in ours, "comment key must be present (null), never omitted"
    assert ours["comment"] is None

    row = (
        service.table("reviews")
        .select("comment")
        .eq("id", created["id"])
        .limit(1)
        .execute()
        .data[0]
    )
    assert row["comment"] is None, "omitted comment must be stored as SQL NULL"


@pytest.mark.parametrize("bad_id", ["not-a-uuid", "12345", "hello-world"])
def test_get_reviews_malformed_product_id_404(client, lenient_client, bad_id):
    """Malformed path ids are client errors: 404 via uuid_or_404, never 5xx."""
    resp = lenient_client.get(review_url(bad_id))
    assert resp.status_code == 404, (
        f"GET reviews with malformed id {bad_id!r} must be 404, got {resp.status_code}"
    )
    assert resp.json()["detail"] == "Not found"


def test_get_reviews_nonexistent_product_uuid_404(client):
    """A well-formed uuid matching no product must 404 on GET too (list_reviews
    checks product existence — same contract as the detail endpoint)."""
    resp = client.get(review_url(str(uuid.uuid4())))
    assert resp.status_code == 404, (
        f"GET reviews for a nonexistent product uuid must be 404, "
        f"got {resp.status_code} (body: {resp.json()})"
    )


def test_get_reviews_invalid_or_expired_token_still_200(
    client, service, aarav_token_m, aarav_id, bad_auth_headers, qa_reviews
):
    """Optional-auth convention: garbage / empty / expired Authorization on
    GET behaves anonymous (200), and a VALID token also stays 200. (Row
    seeded directly: API creation is blocked, see BLOCKER_REASON.)"""
    product = product_by_name(service, CALCULATOR)
    qa_reviews.insert_direct(
        product["id"], aarav_id, rating=2, comment="QA T6 optional-auth probe",
    )

    labels = ["garbage bearer", "empty bearer", "expired token"]
    for label, auth in zip(labels, bad_auth_headers):
        resp = client.get(review_url(product["id"]), headers={"Authorization": auth})
        assert resp.status_code == 200, (
            f"GET reviews with {label} must be treated as anonymous (200), "
            f"got {resp.status_code}"
        )
    valid = client.get(review_url(product["id"]), headers=bearer(aarav_token_m))
    assert valid.status_code == 200, "GET with a valid token must stay 200"


# ============================================ 2. POST — auth & path errors ====

def test_post_reviews_missing_token_401(client, service):
    """POST without any Authorization header -> 401 (auth dependency)."""
    product = product_by_name(service, CALCULATOR)
    resp = client.post(
        review_url(product["id"]), json=review_payload(4, "no auth")
    )
    assert resp.status_code == 401, f"unauthenticated POST must be 401, got {resp.status_code}"
    assert "detail" in resp.json()


def test_post_reviews_garbage_and_expired_tokens_401(
    client, service, bad_auth_headers
):
    """POST with garbage/empty/expired bearer -> 401 — the sharp contrast to
    GET, which must stay 200 for the very same headers."""
    product = product_by_name(service, CALCULATOR)
    labels = ["garbage bearer", "empty bearer", "expired token"]
    for label, auth in zip(labels, bad_auth_headers):
        resp = client.post(
            review_url(product["id"]),
            json=review_payload(4, "bad auth"),
            headers={"Authorization": auth},
        )
        assert resp.status_code == 401, (
            f"POST reviews with {label} must be 401, got {resp.status_code}"
        )
    get_resp = client.get(
        review_url(product["id"]), headers={"Authorization": bad_auth_headers[2]}
    )
    assert get_resp.status_code == 200, (
        "contrast: the same expired token on GET stays 200 (optional-auth)"
    )


def test_post_nonexistent_product_404_exact_detail(client, aarav_token_m):
    """POST to a well-formed uuid of a missing product -> 404 with the exact
    service message 'Product not found'."""
    missing = str(uuid.uuid4())
    resp = client.post(
        review_url(missing), json=review_payload(4, "nowhere"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 404, (
        f"POST review for nonexistent product must be 404, got {resp.status_code}"
    )
    assert resp.json()["detail"] == "Product not found"


def test_post_malformed_product_id_404(client, aarav_token_m):
    """POST to a malformed path id -> 404 'Not found' via uuid_or_404, never
    a 500 from letting garbage reach PostgREST."""
    resp = client.post(
        review_url("not-a-uuid"), json=review_payload(4, "malformed"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 404, (
        f"POST review with malformed id must be 404, got {resp.status_code}"
    )
    assert resp.json()["detail"] == "Not found"


def test_post_unauthenticated_malformed_id_still_401(client):
    """Precedence: the auth dependency runs before path-id validation, so an
    unauthenticated malformed-id POST is 401, not 404."""
    resp = client.post(review_url("not-a-uuid"), json=review_payload(4, "no auth"))
    assert resp.status_code == 401, (
        f"auth must run before path validation, got {resp.status_code}"
    )


# ============================================= 3. POST — rating validation ====

@pytest.mark.parametrize("rating", [0, 6, -1, 100])
def test_post_rating_out_of_range_400_exact_message(
    client, service, aarav_token_m, aarav_id, rating
):
    """Out-of-range int ratings hit the service check: 400 with the exact
    message, no review row, and rating/reviewCount untouched."""
    product = product_by_name(service, CALCULATOR)
    before_rows = len(db_review_rows(service, product["id"], aarav_id))
    before = stored_rating_row(service, product["id"])

    resp = client.post(
        review_url(product["id"]), json=review_payload(rating, "out of range"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 400, f"rating {rating} must be 400, got {resp.status_code}"
    assert resp.json()["detail"] == "Rating must be between 1 and 5"
    assert len(db_review_rows(service, product["id"], aarav_id)) == before_rows, (
        "rejected rating must not create a review row"
    )
    assert stored_rating_row(service, product["id"]) == before, (
        "rejected rating must not touch rating/reviewCount"
    )


def test_post_rating_false_400_exact_message(
    client, service, aarav_token_m, aarav_id
):
    """Pydantic coerces JSON false to the int 0 -> out of range -> the exact
    400 service message, and no row/rating change."""
    product = product_by_name(service, CALCULATOR)
    before_rows = len(db_review_rows(service, product["id"], aarav_id))

    resp = client.post(
        review_url(product["id"]), json=review_payload(False, "bool abuse"),
        headers=bearer(aarav_token_m),
    )
    # StrictInt: JSON false is a type error at the schema boundary (422);
    # a lax-int regression would land on the service's 400 instead.
    assert resp.status_code in (400, 422), (
        f"boolean rating False must be rejected, got {resp.status_code}"
    )
    if resp.status_code == 400:
        assert resp.json()["detail"] == "Rating must be between 1 and 5"
    assert len(db_review_rows(service, product["id"], aarav_id)) == before_rows


def test_post_rating_true_rejected_not_silently_rating_1(
    client, service, aarav_token_m, aarav_id, qa_reviews
):
    """{'rating': true} must be rejected — StrictInt makes it a 422 at the
    schema boundary; the pre-fix lax int coerced it to the genuine int 1
    before create_review ran, so the review was silently created with
    rating 1 (the bug this test guards against)."""
    product = product_by_name(service, CALCULATOR)
    before_rows = len(db_review_rows(service, product["id"], aarav_id))

    resp = client.post(
        review_url(product["id"]), json=review_payload(True, "bool abuse"),
        headers=bearer(aarav_token_m),
    )
    if resp.status_code == 200:  # regression guard: never persist this
        qa_reviews.track(resp.json()["id"], product["id"])
    assert resp.status_code in (400, 422), (
        f"boolean rating True must be rejected, got {resp.status_code}"
    )
    if resp.status_code == 400:
        assert resp.json()["detail"] == "Rating must be between 1 and 5"
    assert len(db_review_rows(service, product["id"], aarav_id)) == before_rows


@pytest.mark.parametrize(
    "payload",
    [
        review_payload("4.5"),
        review_payload("abc"),
        review_payload(4.5),
        review_payload(None),
        {"comment": "rating missing"},
    ],
    ids=["decimal-string", "word-string", "float-fractional", "null", "missing"],
)
def test_post_rating_type_abuse_rejected_client_error(client, aarav_token_m, payload):
    """Non-int, non-coercible rating payloads must be client errors (schema
    422 or service 400) — never 2xx and never 5xx. A random product uuid is
    used so nothing could persist even if a check were missing."""
    resp = client.post(
        review_url(str(uuid.uuid4())), json=payload, headers=bearer(aarav_token_m)
    )
    assert resp.status_code in (400, 422), (
        f"rating payload {payload!r} must be rejected as a client error, "
        f"got {resp.status_code}"
    )


@pytest.mark.parametrize("rating", ["4", 4.0], ids=["numeric-string", "integral-float"])
def test_post_numeric_string_rating_not_accepted_silently(
    client, service, aarav_token_m, qa_reviews, rating
):
    """{'rating': '4'} / {'rating': 4.0} must be rejected with a client error
    (StrictInt: no silent coercion at the schema boundary — 422)."""
    product = product_by_name(service, CALCULATOR)
    resp = client.post(
        review_url(product["id"]), json=review_payload(rating, "coercion probe"),
        headers=bearer(aarav_token_m),
    )
    if resp.status_code == 200:  # current behaviour: coerced + created
        qa_reviews.track(resp.json()["id"], product["id"])
    assert resp.status_code in (400, 422), (
        f"non-int rating {rating!r} must be rejected, got {resp.status_code} "
        f"(body: {resp.json()})"
    )


def test_post_rating_boundaries_1_and_5_accepted(
    client, service, aarav_token_m, rohan_id, qa_reviews
):
    """Ratings 1 and 5 (the exact boundaries) are accepted and stored as
    sent — one per product to respect the one-review-per-user rule."""
    calc = product_by_name(service, CALCULATOR)
    low = qa_reviews.create(
        client, aarav_token_m, calc["id"], rating=1, comment="boundary low"
    )
    assert low["rating"] == 1
    low_row = (
        service.table("reviews").select("rating").eq("id", low["id"]).limit(1).execute().data[0]
    )
    assert low_row["rating"] == 1, "boundary rating 1 must be stored exactly"

    pencils = owned_product(service, PENCILS, rohan_id)
    high = qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=5, comment="boundary high"
    )
    assert high["rating"] == 5
    high_row = (
        service.table("reviews").select("rating").eq("id", high["id"]).limit(1).execute().data[0]
    )
    assert high_row["rating"] == 5, "boundary rating 5 must be stored exactly"


# ============================================ 4. POST — comment validation ====

def test_post_comment_over_1000_400_exact_message(
    client, service, aarav_token_m, aarav_id
):
    """A 1001-char comment -> 400 with the exact service message, no row, no
    rating/reviewCount change."""
    product = product_by_name(service, CALCULATOR)
    before_rows = len(db_review_rows(service, product["id"], aarav_id))
    before = stored_rating_row(service, product["id"])

    resp = client.post(
        review_url(product["id"]),
        json=review_payload(4, "x" * (MAX_COMMENT_LENGTH + 1)),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 400, (
        f"1001-char comment must be 400, got {resp.status_code}"
    )
    assert resp.json()["detail"] == (
        f"Comment must be at most {MAX_COMMENT_LENGTH} characters"
    )
    assert len(db_review_rows(service, product["id"], aarav_id)) == before_rows
    assert stored_rating_row(service, product["id"]) == before


def test_post_comment_exactly_1000_accepted(
    client, service, aarav_token_m, qa_reviews
):
    """The boundary itself: exactly 1000 chars is accepted and stored whole."""
    product = product_by_name(service, CALCULATOR)
    comment = "x" * MAX_COMMENT_LENGTH
    created = qa_reviews.create(
        client, aarav_token_m, product["id"], rating=3, comment=comment
    )
    assert created["comment"] == comment
    row = (
        service.table("reviews")
        .select("comment")
        .eq("id", created["id"])
        .limit(1)
        .execute()
        .data[0]
    )
    assert row["comment"] == comment, "the full 1000-char comment must be stored"


def test_post_comment_stripped_and_limit_applies_after_strip(
    client, service, aarav_token_m, rohan_id, qa_reviews
):
    """Comments are stripped before storage, and the 1000-char limit applies
    AFTER stripping: raw 1003 chars that strip to 1000 are accepted."""
    calc = product_by_name(service, CALCULATOR)
    padded = qa_reviews.create(
        client, aarav_token_m, calc["id"], rating=4, comment="  padded comment  "
    )
    assert padded["comment"] == "padded comment", "comment must be stripped"
    row = (
        service.table("reviews")
        .select("comment")
        .eq("id", padded["id"])
        .limit(1)
        .execute()
        .data[0]
    )
    assert row["comment"] == "padded comment", "DB must store the stripped value"

    pencils = owned_product(service, PENCILS, rohan_id)
    edge = qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=4,
        comment="x" * MAX_COMMENT_LENGTH + "   ",  # raw 1003, stripped 1000
    )
    assert edge["comment"] is not None and len(edge["comment"]) == MAX_COMMENT_LENGTH, (
        "the limit must be applied post-strip: raw 1003 -> stored 1000"
    )


def test_post_whitespace_only_comment_stored_as_null(
    client, service, aarav_token_m, rohan_id, qa_reviews
):
    """A whitespace-only comment becomes SQL NULL and renders as explicit
    null (both when the key is present and when it is over the raw limit but
    empty after stripping — the limit is post-strip by implementation)."""
    calc = product_by_name(service, CALCULATOR)
    created = qa_reviews.create(
        client, aarav_token_m, calc["id"], rating=2, comment="   \n\t  "
    )
    assert "comment" in created and created["comment"] is None, (
        "POST response must render comment as explicit null"
    )
    row = (
        service.table("reviews")
        .select("comment")
        .eq("id", created["id"])
        .limit(1)
        .execute()
        .data[0]
    )
    assert row["comment"] is None, "whitespace-only comment must be stored as NULL"

    pencils = owned_product(service, PENCILS, rohan_id)
    spaces = qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=2, comment=" " * 1001
    )
    assert spaces["comment"] is None, (
        "1001 spaces strip to empty -> accepted as null (post-strip limit)"
    )


# ============================== 5. FR-20 — verified-purchase authorisation ====

def test_post_validation_precedes_buyer_and_product_checks(
    client, service, aarav_token_m, priya_token_m
):
    """Error precedence: invalid rating/comment is a 400 even when the product
    doesn't exist (would-be 404) or the user isn't a buyer (would-be 403)."""
    resp = client.post(
        review_url(str(uuid.uuid4())), json=review_payload(6, "x"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 400, (
        f"invalid rating must beat the product 404, got {resp.status_code}"
    )
    assert resp.json()["detail"] == "Rating must be between 1 and 5"

    calc = product_by_name(service, CALCULATOR)
    resp = client.post(
        review_url(calc["id"]), json=review_payload(6, "x"),
        headers=bearer(priya_token_m),
    )
    assert resp.status_code == 400, (
        f"invalid rating must beat the non-buyer 403, got {resp.status_code}"
    )

    resp = client.post(
        review_url(calc["id"]),
        json=review_payload(4, "x" * (MAX_COMMENT_LENGTH + 1)),
        headers=bearer(priya_token_m),
    )
    assert resp.status_code == 400, (
        f"overlong comment must beat the non-buyer 403, got {resp.status_code}"
    )
    assert resp.json()["detail"] == (
        f"Comment must be at most {MAX_COMMENT_LENGTH} characters"
    )


def test_non_buyer_cannot_review_403(client, service, priya_token_m, priya_id):
    """FR-20: a user with NO Delivered order containing the product is 403'd
    with the exact message; nothing is written and the rating is untouched."""
    product = product_by_name(service, CALCULATOR)
    assert delivered_order_ids_with_product(service, priya_id, product["id"]) == [], (
        "premise: priya must have no Delivered order containing the calculator"
    )
    before = stored_rating_row(service, product["id"])
    before_rows = len(db_review_rows(service, product["id"], priya_id))

    resp = client.post(
        review_url(product["id"]), json=review_payload(5, "not mine"),
        headers=bearer(priya_token_m),
    )
    assert resp.status_code == 403, f"non-buyer must be 403, got {resp.status_code}"
    assert resp.json()["detail"] == (
        "Only buyers with a delivered order of this product can review it"
    )
    assert len(db_review_rows(service, product["id"], priya_id)) == before_rows
    assert stored_rating_row(service, product["id"]) == before


def test_processing_order_buyer_cannot_review_403(
    client, service, aarav_token_m, aarav_id
):
    """FR-20: 'Delivered' is the only qualifying status — aarav's seeded
    Processing order containing the kit does NOT make him a reviewer."""
    product = product_by_name(service, PROCESSING_KIT)
    statuses = order_statuses_for_product(service, aarav_id, product["id"])
    assert statuses, "premise: aarav must have a seeded order containing the kit"
    assert all(s != "Delivered" for s in statuses), (
        f"premise: no Delivered order may contain the kit, got {statuses}"
    )
    before = stored_rating_row(service, product["id"])

    resp = client.post(
        review_url(product["id"]), json=review_payload(4, "still processing"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 403, (
        f"Processing-only buyer must be 403, got {resp.status_code}"
    )
    assert resp.json()["detail"] == (
        "Only buyers with a delivered order of this product can review it"
    )
    assert stored_rating_row(service, product["id"]) == before


# Conditional variant of the blocker: _is_verified_buyer short-circuits on
# "no order_item rows for this product" BEFORE the broken orders query, so
# the 403 contract still holds for products nobody has ever ordered.
BLOCKER_REASON_NEVER_ORDERED = BLOCKER_REASON + (
    " NUANCE (proven by the xpass of this very test): the broken query is only"
    " reached when at least one order_items row references the product — for a"
    " product with NO orders at all the empty-items short-circuit returns False"
    " first and the 403 works. This test therefore xpasses while the DB holds"
    " no order for the desk organiser, and would xfail the moment one appears."
)


@pytest.mark.xfail(strict=False, reason=BLOCKER_REASON_NEVER_ORDERED)
def test_delivered_order_of_different_product_403(
    client, service, aarav_token_m, aarav_id
):
    """FR-20 scoping: aarav IS a Delivered buyer (of the calculator) but has
    no Delivered order containing the desk organiser -> 403 for THAT product.
    Premise-guarded on the organiser having no order_items rows at all (the
    short-circuit that keeps this path clear of the broken query)."""
    organiser = product_by_name(service, DESK_ORGANISER)
    calc = product_by_name(service, CALCULATOR)
    organiser_orders = service.table("order_items").select("order_id").eq(
        "product_id", organiser["id"]
    ).execute().data
    assert organiser_orders == [], (
        "premise: the desk organiser must have no order_items rows — if it "
        "ever gains one, the broken buyer lookup (BLOCKER_REASON) turns this "
        "403 path into a 503 and the test degrades to xfail"
    )
    assert delivered_order_ids_with_product(service, aarav_id, calc["id"]), (
        "premise: aarav must be a Delivered buyer of the calculator"
    )
    assert delivered_order_ids_with_product(service, aarav_id, organiser["id"]) == [], (
        "premise: aarav must have no Delivered order containing the organiser"
    )
    before = stored_rating_row(service, organiser["id"])

    resp = client.post(
        review_url(organiser["id"]), json=review_payload(5, "wrong product"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 403, (
        f"Delivered buyer of a DIFFERENT product must be 403 here, got {resp.status_code}"
    )
    assert resp.json()["detail"] == (
        "Only buyers with a delivered order of this product can review it"
    )
    assert stored_rating_row(service, organiser["id"]) == before


def test_processing_then_delivered_order_stateful_403_then_created(
    client, service, aarav_token_m, aarav_id, priya_token_m, sell_category,
    qa_listings, qa_orders, qa_reviews,
):
    """The full state ladder on API-created state: a Processing order does not
    qualify (403); flipping that same order to Delivered unlocks the review
    (created), and the new product's rating/reviewCount are recomputed."""
    listing = create_qa_listing(
        client, priya_token_m, qa_listings, sell_category, price=49.5, stock=3
    )
    qa_orders.snapshot_product(listing["id"])
    order = qa_orders.place(
        client, aarav_token_m,
        order_payload([line(listing["id"], 1)], "Cash on Delivery",
                      address=INLINE_ADDRESS),
    )
    assert order["status"] == "Processing"

    blocked = client.post(
        review_url(listing["id"]), json=review_payload(5, "processing still"),
        headers=bearer(aarav_token_m),
    )
    assert blocked.status_code == 403, (
        f"Processing order must NOT qualify (FR-20), got {blocked.status_code}"
    )

    service.table("orders").update({"status": "Delivered"}).eq(
        "id", order["id"]
    ).execute()

    created = qa_reviews.create(
        client, aarav_token_m, listing["id"], rating=5, comment="delivered now"
    )
    assert created["userName"] == profile_fields(service, aarav_id)["full_name"]
    assert_rating_recomputed(service, listing["id"], min_reviews=1)


# ================================================= 6. duplicates and FR-21 ====

def test_second_review_same_product_409(
    client, service, aarav_token_m, aarav_id, qa_reviews
):
    """One review per user per product: the second POST -> 409 with the exact
    message and still exactly one row for the pair."""
    product = product_by_name(service, CALCULATOR)
    first = qa_reviews.create(
        client, aarav_token_m, product["id"], rating=4, comment="first"
    )

    resp = client.post(
        review_url(product["id"]), json=review_payload(3, "second"),
        headers=bearer(aarav_token_m),
    )
    assert resp.status_code == 409, (
        f"second review must be 409, got {resp.status_code}"
    )
    assert resp.json()["detail"] == "You already reviewed this product"

    rows = db_review_rows(service, product["id"], aarav_id)
    assert len(rows) == 1 and rows[0]["id"] == first["id"], (
        "exactly the first review row must remain after the 409"
    )


def test_fr21_rating_recomputed_after_single_review(
    client, service, aarav_token_m, aarav_id, rohan_id, qa_reviews
):
    """FR-21: after a successful review, products.rating == ROUND(avg,1) and
    review_count == row count, recomputed independently from the reviews
    table (Decimal + ROUND_HALF_UP, mirroring the RPC's numeric math)."""
    pencils = owned_product(service, PENCILS, rohan_id)
    assert delivered_order_ids_with_product(service, aarav_id, pencils["id"]), (
        "premise: aarav's seeded Delivered order contains the pencils"
    )

    qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=4, comment="FR-21 single"
    )
    assert_rating_recomputed(service, pencils["id"], min_reviews=1)


def test_fr21_second_user_review_updates_rating_and_count(
    client, service, aarav_token_m, priya_token_m, aarav_id, priya_id, rohan_id,
    qa_reviews, qa_orders,
):
    """FR-21 update path: a second successful review (different user, same
    product) moves rating AND reviewCount again; GET lists the pair
    newest-first with the right userNames and an explicit null comment."""
    pencils = owned_product(service, PENCILS, rohan_id)
    qa_orders.snapshot_product(pencils["id"])
    order = qa_orders.place(
        client, priya_token_m,
        order_payload([line(pencils["id"], 1)], "Cash on Delivery",
                      address=INLINE_ADDRESS),
    )
    service.table("orders").update({"status": "Delivered"}).eq(
        "id", order["id"]
    ).execute()

    first = qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=4, comment="FR-21 first"
    )
    time.sleep(0.1)  # guarantee a distinct created_at
    second = qa_reviews.create(
        client, priya_token_m, pencils["id"], rating=2, omit_comment=True
    )

    assert_rating_recomputed(service, pencils["id"], min_reviews=2)

    resp = client.get(review_url(pencils["id"]))
    assert resp.status_code == 200
    items = resp.json()["items"]
    pos = {item["id"]: index for index, item in enumerate(items)}
    assert pos[second["id"]] < pos[first["id"]], (
        "newest-first: priya's later review must precede aarav's"
    )
    parsed = [datetime.fromisoformat(i["createdAt"]) for i in items]
    assert parsed == sorted(parsed, reverse=True), "whole list must be created_at desc"

    a_item = next(i for i in items if i["id"] == first["id"])
    p_item = next(i for i in items if i["id"] == second["id"])
    assert a_item["userName"] == profile_fields(service, aarav_id)["full_name"]
    assert p_item["userName"] == profile_fields(service, priya_id)["full_name"]
    assert "comment" in p_item and p_item["comment"] is None, (
        "the omitted comment must render as an explicit null in GET too"
    )


# ======================================================= 7. payload shapes ====

def test_post_response_shape_matches_get_item_exactly(
    client, service, aarav_token_m, aarav_id, rohan_id, qa_reviews
):
    """POST response must equal the GET list item for the same review EXACTLY
    (same key set, same values, explicit comment field), with userName equal
    to the reviewer's profile full_name."""
    pencils = owned_product(service, PENCILS, rohan_id)
    body = qa_reviews.create(
        client, aarav_token_m, pencils["id"], rating=5, comment="shape check"
    )

    assert set(body) == REVIEW_ITEM_KEYS, (
        f"POST payload keys must be exactly the review item shape: {sorted(body)}"
    )
    assert_review_shape(body)

    resp = client.get(review_url(pencils["id"]))
    assert resp.status_code == 200
    item = next(i for i in resp.json()["items"] if i["id"] == body["id"])
    assert body == item, (
        f"POST response must equal the GET item exactly:\nPOST: {body}\nGET:  {item}"
    )
    assert body["userName"] == profile_fields(service, aarav_id)["full_name"]
    uuid.UUID(body["id"])
    datetime.fromisoformat(body["createdAt"])


# ================================================== 8. cleanup robustness ====

def test_presweep_tolerates_preexisting_rows_and_restores(
    client, service, aarav_token_m, priya_token_m, aarav_id, sell_category,
    qa_listings, qa_orders, qa_reviews, t6_pristine,
):
    """Crash tolerance, proven live: plant a 'crashed-run' review on a seeded
    product (+ rating recompute) and an orphan QA listing with an order and a
    review, then run the presweep — everything planted is gone and the seeded
    product's rating/reviewCount are back to the pristine snapshot AND the
    recomputed truth."""
    calc = product_by_name(service, CALCULATOR)
    planted = qa_reviews.insert_direct(
        calc["id"], aarav_id, rating=3, comment="planted crashed-run leftover"
    )
    recompute_rating(service, calc["id"])
    assert Decimal(str(stored_rating_row(service, calc["id"])["rating"])) == Decimal("3.0"), (
        "premise: the planted row must have recomputed the product rating"
    )

    listing = create_qa_listing(
        client, priya_token_m, qa_listings, sell_category, price=10, stock=2
    )
    qa_orders.snapshot_product(listing["id"])
    order = qa_orders.place(
        client, aarav_token_m,
        order_payload([line(listing["id"], 1)], "Cash on Delivery",
                      address=INLINE_ADDRESS),
    )
    qa_reviews.insert_direct(listing["id"], aarav_id, rating=2, comment="planted on listing")

    presweep_t6_leftovers(service)

    assert service.table("products").select("id").eq("id", listing["id"]).limit(1).execute().data == [], \
        "orphan QA T6 listing must be swept"
    assert service.table("orders").select("id").eq("id", order["id"]).limit(1).execute().data == [], \
        "the orphan order must be swept"
    assert service.table("reviews").select("id").eq("id", planted["id"]).limit(1).execute().data == [], \
        "the planted demo-user review must be swept"

    snap = t6_pristine[calc["id"]]
    stored = stored_rating_row(service, calc["id"])
    assert Decimal(str(stored["rating"])) == Decimal(str(snap["rating"])), (
        f"rating not restored for {snap['name']!r}"
    )
    assert stored["review_count"] == snap["review_count"], (
        f"reviewCount not restored for {snap['name']!r}"
    )
    avg, count = expected_rating_from_table(service, calc["id"])
    assert Decimal(str(stored["rating"])) == avg and stored["review_count"] == count, (
        "restored values must equal the recomputed truth from the reviews table"
    )


def test_zz_seeded_products_rating_review_count_restored(
    service, t6_pristine, aarav_id, priya_id
):
    """Final proof for the cleanup contract: after every test in this file,
    each seeded product this module touched carries EXACTLY its starting
    rating/reviewCount, those values equal the recomputed truth from the
    reviews table, no demo-user review rows remain on them, and no QA T6
    listings are left behind."""
    for pid, snap in t6_pristine.items():
        stored = stored_rating_row(service, pid)
        assert Decimal(str(stored["rating"])) == Decimal(str(snap["rating"])), (
            f"rating not restored for seeded product {snap['name']!r}"
        )
        assert stored["review_count"] == snap["review_count"], (
            f"reviewCount not restored for seeded product {snap['name']!r}"
        )
        avg, count = expected_rating_from_table(service, pid)
        assert Decimal(str(stored["rating"])) == avg, (
            f"stored rating != recomputed truth for {snap['name']!r}"
        )
        assert stored["review_count"] == count, (
            f"stored reviewCount != recomputed truth for {snap['name']!r}"
        )

    for product_name, emails in SEEDED_SWEEP_PAIRS:
        prods = (
            service.table("products")
            .select("id")
            .eq("name", product_name)
            .limit(1)
            .execute()
            .data
        )
        assert prods, f"seeded product {product_name!r} must exist"
        for email in emails:
            uid = service_profile(service, email)["id"]
            assert db_review_rows(service, prods[0]["id"], uid) == [], (
                f"leftover review by {email} on {product_name!r}"
            )

    leftovers = (
        service.table("products")
        .select("id")
        .like("name", f"{LISTING_NAME_PREFIX}%")
        .execute()
        .data
    )
    assert leftovers == [], "no QA T6 listings may remain after the module"
