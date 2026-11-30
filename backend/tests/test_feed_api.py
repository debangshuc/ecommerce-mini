"""Adversarial API tests for the T3a feed slice: GET /api/feed/products —
personalized ranking (FR-10), anonymous popularity fallback, verified-requester
discount (FR-8), FR-16 freshness, optional-auth behaviour, and the full
register-picks -> feed integration (specs/03 Feed section).

Additive QA slice — no existing test file or production code is modified.

Cleanup/determinism model:
- aarav's product_views are wiped at the START of the personalization test
  (explicitly sanctioned: demo account, views rebuild naturally) and every
  view row the tests create is deleted again afterwards; popularity bumps are
  restored to the pre-test value in ``finally`` blocks.
- the register-integration user lives in the t2b-qa- namespace, is tracked in
  the session qa_registry and admin-deleted at teardown (FK cascades remove
  the profile); its otp_codes row is removed by the used_phones teardown.
- no secret, token, or .env value is ever printed.
"""

import pytest
from t2b_helpers import (
    REGISTER,
    login_tokens,
    patch_auto_confirm,
    qa_email,
    register_payload,
    request_verify_token,
    track_registered_user,
)

from t3a_helpers import (  # noqa: F401 — aarav_id/aarav_token/bad_auth_headers are fixtures
    AARAV_EMAIL,
    FEED,
    aarav_id,
    aarav_token,
    assert_product_shape,
    bad_auth_headers,
    bearer,
    delete_view_rows,
    detail_url,
    expected_discounted_price,
    priya_token,
    service_profile,
    set_popularity,
    view_ids,
)

# aarav's seeded picks (seed.py — asserted, not assumed)
AARAV_PICKS = ["notebooks", "pens-pencils", "exam-essentials"]


# -------------------------------------------------------- anonymous fallback ----

def test_feed_anonymous_popularity_fallback(client) -> None:
    """Signed-out feed: 200, non-empty, <= default limit 24, popularity
    non-increasing, NO discountedPrice anywhere (FR-8/FR-10/FR-16)."""
    resp = client.get(FEED)
    assert resp.status_code == 200, f"GET /feed/products -> {resp.status_code}"
    items = resp.json()
    assert isinstance(items, list) and items, "anonymous feed must be non-empty"
    assert len(items) <= 24, f"default feed limit is 24, got {len(items)}"
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids)), "duplicate products in feed"
    pops = [item["popularity"] for item in items]
    assert pops == sorted(pops, reverse=True), (
        f"signed-out feed must be popularity-ordered, got {pops[:10]}..."
    )
    for item in items:
        assert_product_shape(item, discounted=False)


def test_feed_respects_limit_param(client) -> None:
    resp = client.get(FEED, params={"limit": 5})
    assert resp.status_code == 200
    items = resp.json()
    assert 0 < len(items) <= 5
    resp = client.get(FEED, params={"limit": 1})
    assert resp.status_code == 200 and len(resp.json()) == 1


def test_feed_limit_bounds_rejected_as_client_error(client) -> None:
    for bad in ({"limit": 0}, {"limit": 101}):
        resp = client.get(FEED, params=bad)
        assert resp.status_code in (400, 422), f"limit={bad} -> {resp.status_code}"


def test_feed_nonverified_student_no_discount(client, priya_token) -> None:
    """Authed feed for a non-verified requester: no discountedPrice anywhere."""
    resp = client.get(FEED, headers=bearer(priya_token))
    assert resp.status_code == 200, f"feed (priya) -> {resp.status_code}"
    for item in resp.json():
        assert_product_shape(item, discounted=False)


# ------------------------------------------------------------- personalization ----

def test_feed_personalization_picks_then_calculator_views(
    client, service, aarav_token, aarav_id
) -> None:
    """FR-10 end-to-end for the seeded demo user:
    - fresh state (no views): top item comes from his picked categories;
    - after 3 authenticated calculator detail views, calculators outrank the
      picks: 5*(1 + 0.9 + 0.81) = 13.55 > 10 pick weight;
    - every authed feed item carries discountedPrice.
    The seed contains only TWO calculators, so the three recency views are
    three detail calls (the first calculator is viewed twice) — the decay sum
    over three views is order-independent.
    """
    # determinism: clear aarav's view history (demo account — rebuilds naturally)
    service.table("product_views").delete().eq("user_id", aarav_id).execute()

    profile = service_profile(service, AARAV_EMAIL)
    assert profile["category_picks"] == AARAV_PICKS, (
        f"aarav's seeded picks changed: {profile['category_picks']}"
    )

    initial = client.get(FEED, headers=bearer(aarav_token))
    assert initial.status_code == 200
    initial_items = initial.json()
    assert initial_items, "personalized feed must not be empty"
    assert initial_items[0]["category"] in AARAV_PICKS, (
        f"with only picks scored, top feed item must be in {AARAV_PICKS}, "
        f"got {initial_items[0]['category']}"
    )
    for item in initial_items:
        assert_product_shape(item, discounted=True)
        assert item["discountedPrice"] == expected_discounted_price(item["price"])

    calculators = (
        service.table("products")
        .select("id,popularity")
        .eq("category_slug", "calculators")
        .execute()
        .data
    )
    assert len(calculators) == 2, "seed must contain exactly two calculator products"
    before_pops = {row["id"]: row["popularity"] or 0 for row in calculators}
    before_ids = {row["id"]: view_ids(service, aarav_id, row["id"]) for row in calculators}

    try:
        # three authenticated detail views on calculator products
        for pid in (calculators[0]["id"], calculators[1]["id"], calculators[0]["id"]):
            resp = client.get(detail_url(pid), headers=bearer(aarav_token))
            assert resp.status_code == 200, f"calculator detail -> {resp.status_code}"

        boosted = client.get(FEED, headers=bearer(aarav_token))
        assert boosted.status_code == 200
        boosted_items = boosted.json()
        assert boosted_items, "feed must not be empty after views"
        assert boosted_items[0]["category"] == "calculators", (
            "recency-weighted views (5*(1+.9+.81)=13.55) must outrank the +10 pick weight"
        )
    finally:
        # remove exactly the view rows created here + restore popularity
        for row in calculators:
            pid = row["id"]
            delete_view_rows(service, view_ids(service, aarav_id, pid) - before_ids[pid])
            set_popularity(service, pid, before_pops[pid])


# ---------------------------------------------------------- optional-auth abuse ----

def test_feed_with_bad_tokens_behaves_anonymous(client, bad_auth_headers) -> None:
    """specs/03: invalid/expired/empty bearer on /feed/products is anonymous —
    200 (never 401), popularity fallback, no discountedPrice."""
    for header in bad_auth_headers:
        resp = client.get(FEED, headers={"Authorization": header})
        assert resp.status_code == 200, f"bad token must not 401 on feed -> {resp.status_code}"
        items = resp.json()
        assert items, "anonymous fallback feed must be non-empty"
        pops = [item["popularity"] for item in items]
        assert pops == sorted(pops, reverse=True), "bad-token feed must fall back to popularity order"
        for item in items:
            assert_product_shape(item, discounted=False)


# ------------------------------------------------- register-picks integration ----

def test_registered_picks_drive_feed(client, service, fresh_phone, qa_registry, monkeypatch) -> None:
    """FR-3/FR-10 integration: a freshly registered user whose only pick is
    'art-craft' must get an art-craft-topped feed on first login."""
    patch_auto_confirm(monkeypatch)
    phone = fresh_phone()
    token = request_verify_token(client, phone)
    email = qa_email()
    resp = client.post(REGISTER, json=register_payload(
        email=email, phone=phone, verify_token=token, category_slugs=["art-craft"]))
    assert resp.status_code == 200, f"register -> {resp.status_code}"
    track_registered_user(service, qa_registry, email)

    session = login_tokens(client, email)
    feed = client.get(FEED, headers=bearer(session["accessToken"]))
    assert feed.status_code == 200, f"feed for fresh user -> {feed.status_code}"
    items = feed.json()
    assert items, "feed for a fresh user must not be empty"
    assert items[0]["category"] == "art-craft", (
        f"top feed item must come from the user's only pick 'art-craft', "
        f"got {items[0]['category']}"
    )
    # qa_registry teardown admin-deletes the auth user (cascades profile);
    # the otp_codes row for `phone` is removed by the used_phones teardown.
