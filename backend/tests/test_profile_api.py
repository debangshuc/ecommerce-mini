"""Adversarial API tests for the T3b slice: PATCH /api/profile (FR-22),
PUT /api/profile/categories (FR-23), addresses CRUD + default handling
(FR-22, specs/03 Profile & addresses).

Additive QA slice — no existing test file or production code is modified.

Coverage map (task spec):
  1. auth matrix — 401 for every endpoint x {no token, garbage token, empty bearer}
  2. GET /addresses contract for aarav (exact keys, single default, DB cross-check)
  3. POST -> PATCH-default -> DELETE lifecycle (incl. default reassignment)
  4. POST validation — missing field 422, blank/whitespace field 400 {"detail": str}
  5. Owner scoping — aarav cannot see/delete/re-default priya's address (404)
  6. PATCH /profile — DB-verified updates, `phone` ignored (FR-22), blank name 400,
     empty body no-op, full camelCase User response
  7. PUT /profile/categories — DB-verified, []/unknown 400, duplicate handling,
     FR-10 integration (picks drive the personalized feed)
  8. /api/auth/me consistency after a profile PATCH
  9. seeded-state pristine check at end of file (re-run safety)

Cleanup: see t3b_helpers.py — aarav's profile fields/picks are restored to the
exact seed values around every mutating test, created addresses are deleted,
QA users live in the t2b-qa- namespace (session qa_registry teardown). No
secret, token, or .env value is ever printed.
"""

import uuid

import pytest
from t2b_helpers import (
    ME,
    ADDRESS_KEYS,
    USER_KEYS,
    login_tokens,
    patch_auto_confirm,
    register_confirmed_user,
)
from t3a_helpers import (  # noqa: F401 — fixtures are re-exported for pytest
    AARAV_EMAIL,
    EMPTY_BEARER,
    FEED,
    GARBAGE_BEARER,
    aarav_id,
    aarav_token,
    assert_product_shape,
    bearer,
    lenient_client,
)

from t3b_helpers import (  # noqa: F401 — aarav_profile_guard/priya_id are fixtures
    ADDRESSES,
    AARAV_SEED_ADDRESS_LABELS,
    AARAV_SEED_COLLEGE,
    AARAV_SEED_FULL_NAME,
    AARAV_SEED_PICKS,
    AARAV_SEED_PHONE,
    PROFILE,
    PROFILE_CATEGORIES,
    QA_ADDRESS_LABEL_PREFIX,
    address_tracker,
    address_url,
    aarav_profile_guard,
    db_addresses,
    default_url,
    priya_id,
    profile_fields,
    qa_address_payload,
)

# ------------------------------------------------------------------ helpers ----

_UNKNOWN_UUID = str(uuid.uuid4())  # well-formed but belongs to nobody


def single_default_ids(rows: list[dict]) -> list[str]:
    return [r["id"] for r in rows if r["isDefault"]]


def assert_user_shape(body: dict, *, user_id: str, email: str) -> None:
    """Frontend `User` contract: exactly the camelCase keys, no snake_case."""
    assert set(body) == USER_KEYS, (
        f"User payload keys must be exactly {sorted(USER_KEYS)}, got {sorted(body)}"
    )
    assert body["id"] == user_id
    assert body["email"] == email
    assert isinstance(body["addresses"], list)
    for row in body["addresses"]:
        assert set(row) == ADDRESS_KEYS, (
            f"nested Address keys must be exactly {sorted(ADDRESS_KEYS)}, got {sorted(row)}"
        )


# ============================================================================
# 1. Auth matrix — every profile/addresses endpoint demands a valid bearer
# ============================================================================

AUTH_CASES = [
    ("PATCH", PROFILE, {"fullName": "Auth Probe"}),
    ("PUT", PROFILE_CATEGORIES, {"categorySlugs": ["art-craft"]}),
    ("GET", ADDRESSES, None),
    ("POST", ADDRESSES, qa_address_payload()),
    ("DELETE", address_url(_UNKNOWN_UUID), None),
    ("PATCH", default_url(_UNKNOWN_UUID), None),
]
_AUTH_IDS = [f"{method} {path}" for method, path, _ in AUTH_CASES]


@pytest.mark.parametrize("method,path,body", AUTH_CASES, ids=_AUTH_IDS)
@pytest.mark.parametrize("variant", ["none", "garbage", "empty-bearer"])
def test_profile_endpoints_require_auth(client, method, path, body, variant) -> None:
    """No token, a syntactically-garbage token, and an empty Bearer value must
    all be 401 on EVERY T3b endpoint — 404 (unknown id) and 400 (validation)
    must never leak past the auth check."""
    headers = {
        "none": None,
        "garbage": {"Authorization": GARBAGE_BEARER},
        "empty-bearer": {"Authorization": EMPTY_BEARER},
    }[variant]
    resp = client.request(method, path, json=body, headers=headers)
    assert resp.status_code == 401, (
        f"{method} {path} with {variant!r} auth -> {resp.status_code}, expected 401"
    )
    detail = resp.json().get("detail")
    assert isinstance(detail, str) and detail, "401 must carry a string detail"


# ============================================================================
# 2. GET /api/addresses — exact contract for the seeded demo user
# ============================================================================

def test_list_addresses_exact_contract(client, service, aarav_token, aarav_id) -> None:
    """aarav has exactly 2 seeded addresses; each row is exactly the frontend
    Address shape (camelCase, no extras), exactly one isDefault true, and the
    payload matches the DB rows field-for-field."""
    resp = client.get(ADDRESSES, headers=bearer(aarav_token))
    assert resp.status_code == 200, f"GET /addresses (aarav) -> {resp.status_code}"
    rows = resp.json()
    assert isinstance(rows, list) and len(rows) == 2, (
        f"aarav must have exactly 2 seeded addresses, got {len(rows)}"
    )
    for row in rows:
        assert set(row) == ADDRESS_KEYS, (
            f"Address keys must be exactly {sorted(ADDRESS_KEYS)}, got {sorted(row)}"
        )
        assert isinstance(row["id"], str) and row["id"]
        assert isinstance(row["isDefault"], bool)
    assert len(single_default_ids(rows)) == 1, (
        f"exactly one address must be default, got {single_default_ids(rows)}"
    )
    assert {r["label"] for r in rows} == AARAV_SEED_ADDRESS_LABELS, (
        f"aarav's seeded labels must be {sorted(AARAV_SEED_ADDRESS_LABELS)}, "
        f"got {sorted(r['label'] for r in rows)}"
    )

    db = {r["id"]: r for r in db_addresses(service, aarav_id)}
    assert {r["id"] for r in rows} == set(db), "API rows must match the DB rows"
    for row in rows:
        d = db[row["id"]]
        assert row["label"] == d["label"]
        assert row["fullName"] == d["full_name"]
        assert row["phone"] == d["phone"]
        assert row["line1"] == d["line1"]
        assert row["city"] == d["city"]
        assert row["state"] == d["state"]
        assert row["pincode"] == d["pincode"]
        assert row["isDefault"] == d["is_default"]

    # PATCH-default on the already-default address is idempotent: 200 and the
    # invariant "exactly one default, the same one" still holds afterwards.
    current_default = single_default_ids(rows)[0]
    again = client.patch(default_url(current_default), headers=bearer(aarav_token))
    assert again.status_code == 200, f"re-default -> {again.status_code}"
    after = client.get(ADDRESSES, headers=bearer(aarav_token)).json()
    assert single_default_ids(after) == [current_default], (
        "re-defaulting the same address must leave exactly that one default"
    )


# ============================================================================
# 3. POST -> PATCH-default -> DELETE lifecycle
# ============================================================================

def test_address_create_default_delete_lifecycle(
    client, service, aarav_token, aarav_id, address_tracker
) -> None:
    """aarav already has addresses, so a new one must NOT become default
    (first-address rule does not apply); promote it, delete it, and the default
    must fall back to exactly one of his seeded addresses."""
    seeded_rows = db_addresses(service, aarav_id)
    seeded_ids = {r["id"] for r in seeded_rows}

    created = client.post(ADDRESSES, json=qa_address_payload(), headers=bearer(aarav_token))
    assert created.status_code == 200, f"POST /addresses -> {created.status_code}"
    row = created.json()
    assert set(row) == ADDRESS_KEYS, f"created address keys: {sorted(row)}"
    address_tracker.append(row["id"])

    assert row["isDefault"] is False, (
        "a new address for a user WITH addresses must not become default"
    )
    assert row["label"] == qa_address_payload()["label"]

    db_row = next(r for r in db_addresses(service, aarav_id) if r["id"] == row["id"])
    assert db_row["is_default"] is False, "DB must agree: not default"
    assert db_row["line1"] == qa_address_payload()["line1"]
    assert db_row["pincode"] == qa_address_payload()["pincode"]

    listed = client.get(ADDRESSES, headers=bearer(aarav_token)).json()
    assert len(listed) == 3, f"list must grow to 3, got {len(listed)}"
    assert {r["id"] for r in listed} == seeded_ids | {row["id"]}

    # --- promote to default: it becomes the ONLY default ------------------
    promoted = client.patch(default_url(row["id"]), headers=bearer(aarav_token))
    assert promoted.status_code == 200, f"PATCH default -> {promoted.status_code}"
    assert promoted.json()["id"] == row["id"]
    assert promoted.json()["isDefault"] is True
    listed = client.get(ADDRESSES, headers=bearer(aarav_token)).json()
    assert single_default_ids(listed) == [row["id"]], (
        f"promoted address must be the ONLY default, got {single_default_ids(listed)}"
    )
    db_defaults = [r for r in db_addresses(service, aarav_id) if r["is_default"]]
    assert [r["id"] for r in db_defaults] == [row["id"]], "DB must agree on the single default"

    # --- delete it: default is reassigned to exactly one remaining ---------
    removed = client.delete(address_url(row["id"]), headers=bearer(aarav_token))
    assert removed.status_code == 200, f"DELETE -> {removed.status_code}"
    assert removed.json() == {"ok": True}, f"DELETE body must be {{'ok': True}}, got {removed.json()}"

    listed = client.get(ADDRESSES, headers=bearer(aarav_token)).json()
    assert len(listed) == 2, f"list must be back to 2, got {len(listed)}"
    assert {r["id"] for r in listed} == seeded_ids, "no seeded address may be lost"
    defaults = single_default_ids(listed)
    assert len(defaults) == 1 and defaults[0] in seeded_ids, (
        f"default must be reassigned to exactly one seeded address, got {defaults}"
    )
    db_defaults = [r for r in db_addresses(service, aarav_id) if r["is_default"]]
    assert len(db_defaults) == 1, "DB must hold exactly one default after reassignment"


# ============================================================================
# 4. POST /api/addresses validation
# ============================================================================

_REQUIRED_FIELDS = ["label", "fullName", "phone", "line1", "city", "state", "pincode"]


@pytest.mark.parametrize("missing", _REQUIRED_FIELDS)
def test_create_address_missing_field_422(client, aarav_token, missing) -> None:
    """Any missing required field is a pydantic 422 (never a 500/200)."""
    payload = qa_address_payload()
    del payload[missing]
    resp = client.post(ADDRESSES, json=payload, headers=bearer(aarav_token))
    assert resp.status_code == 422, (
        f"POST /addresses without {missing!r} -> {resp.status_code}, expected 422"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("label", ""),
        ("label", "   "),
        ("fullName", "  "),
        ("phone", " "),
        ("line1", ""),
        ("city", "   "),
        ("state", " "),
        ("pincode", "   "),
    ],
    ids=lambda v: repr(v) if isinstance(v, str) else str(v),
)
def test_create_address_blank_field_400(
    client, service, aarav_token, aarav_id, address_tracker, field, value
) -> None:
    """Empty/whitespace-only fields are 400 with a string detail (server-side
    validation after stripping) — and nothing may be inserted."""
    resp = client.post(
        ADDRESSES,
        json=qa_address_payload(**{field: value}),
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 400, (
        f"POST /addresses with {field}={value!r} -> {resp.status_code}, expected 400"
    )
    body = resp.json()
    assert isinstance(body.get("detail"), str) and body["detail"], (
        f"400 body must be {{'detail': <str>}}, got {body}"
    )
    assert len(db_addresses(service, aarav_id)) == 2, (
        f"a rejected address must not be inserted (field {field}={value!r})"
    )


# ============================================================================
# 5. Owner scoping + unknown ids
# ============================================================================

def test_owner_scoping_and_unknown_ids(
    client, service, aarav_token, aarav_id, priya_id, address_tracker
) -> None:
    """A row belonging to priya is invisible to aarav: not in his list, and
    DELETE / PATCH-default on it are plain 404s that leave the row untouched.
    Well-formed-but-unknown uuids are 404 too."""
    inserted = (
        service.table("addresses")
        .insert({
            "user_id": priya_id,
            "label": f"{QA_ADDRESS_LABEL_PREFIX} Priya Extra",
            "full_name": "Priya Patel",
            "phone": "9812345678",
            "line1": "QA Scoping Lane 42",
            "city": "Pune",
            "state": "Maharashtra",
            "pincode": "411005",
            "is_default": False,
        })
        .execute()
        .data[0]
    )
    foreign_id = inserted["id"]
    address_tracker.append(foreign_id)  # cleaned up even if an assert fires

    # not in aarav's list
    listed = client.get(ADDRESSES, headers=bearer(aarav_token)).json()
    assert len(listed) == 2, f"aarav must still see only his 2 addresses, got {len(listed)}"
    assert foreign_id not in {r["id"] for r in listed}, "another user's address leaked into the list"

    # DELETE someone else's address -> 404, row untouched
    resp = client.delete(address_url(foreign_id), headers=bearer(aarav_token))
    assert resp.status_code == 404, f"foreign DELETE -> {resp.status_code}, expected 404"
    assert isinstance(resp.json().get("detail"), str)

    # PATCH-default someone else's address -> 404, row untouched
    resp = client.patch(default_url(foreign_id), headers=bearer(aarav_token))
    assert resp.status_code == 404, f"foreign PATCH default -> {resp.status_code}, expected 404"

    still_there = (
        service.table("addresses").select("*").eq("id", foreign_id).limit(1).execute().data
    )
    assert still_there, "404 on a foreign address must not delete the row"
    assert still_there[0]["is_default"] is False and still_there[0]["line1"] == "QA Scoping Lane 42", (
        "the foreign row must be unmodified"
    )
    priya_home = (
        service.table("addresses")
        .select("id,is_default")
        .eq("user_id", priya_id)
        .eq("label", "Home")
        .limit(1)
        .execute()
        .data
    )
    assert priya_home and priya_home[0]["is_default"] is True, (
        "priya's seeded default must be untouched by aarav's 404 attempts"
    )

    # well-formed but unknown uuid -> 404 on both verbs
    resp = client.delete(address_url(_UNKNOWN_UUID), headers=bearer(aarav_token))
    assert resp.status_code == 404, f"unknown-uuid DELETE -> {resp.status_code}, expected 404"
    resp = client.patch(default_url(_UNKNOWN_UUID), headers=bearer(aarav_token))
    assert resp.status_code == 404, f"unknown-uuid PATCH default -> {resp.status_code}, expected 404"


@pytest.mark.xfail(
    strict=False,
    reason="BUG (same class as the T3a product-detail finding): a non-uuid address id "
    "reaches PostgREST unvalidated (delete_address/set_default_address eq('id', "
    "'not-a-uuid')) and the raised APIError is unmapped -> 500; specs/03 conventions "
    "require 404-missing (or at worst 400-validation), never 500.",
)
@pytest.mark.parametrize("verb", ["delete", "default"])
def test_malformed_address_id_is_client_error_not_500(
    lenient_client, aarav_token, verb
) -> None:
    """A non-uuid address id must map to a 4xx client error — never an
    unhandled 500 (mirrors test_catalog_api.py's malformed-id probe)."""
    url = address_url("not-a-uuid") if verb == "delete" else default_url("not-a-uuid")
    resp = (
        lenient_client.delete(url, headers=bearer(aarav_token))
        if verb == "delete"
        else lenient_client.patch(url, headers=bearer(aarav_token))
    )
    assert resp.status_code in (400, 404), (
        f"malformed address id ({verb}) -> {resp.status_code} (unhandled PostgREST "
        f"invalid-input error leaking as 500)"
    )


# ============================================================================
# 6. PATCH /api/profile (FR-22)
# ============================================================================

def test_patch_profile_updates_name_and_college_db_verified(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    """fullName/college updates persist to the DB and come back in the full
    camelCase User shape (id, fullName, email, phone, college, addresses,
    isStudentVerified)."""
    new_name, new_college = "Aarav Sharma (QA)", "IIT Patna QA Campus"
    resp = client.patch(
        PROFILE, json={"fullName": new_name, "college": new_college}, headers=bearer(aarav_token)
    )
    assert resp.status_code == 200, f"PATCH /profile -> {resp.status_code}"
    body = resp.json()
    assert_user_shape(body, user_id=aarav_profile_guard, email=AARAV_EMAIL)
    assert body["fullName"] == new_name, f"response fullName: {body['fullName']!r}"
    assert body["college"] == new_college, f"response college: {body['college']!r}"
    assert body["isStudentVerified"] is True, "aarav (allowlisted+confirmed) must be verified"
    assert body["phone"] == AARAV_SEED_PHONE, "phone must not change in a profile PATCH"

    db = profile_fields(service, aarav_profile_guard)
    assert db["full_name"] == new_name, f"DB full_name not updated: {db['full_name']!r}"
    assert db["college"] == new_college, f"DB college not updated: {db['college']!r}"


def test_patch_profile_ignores_phone_fr22(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    """FR-22: `phone` in the body is ignored — 200, no error, DB phone unchanged
    — both alongside other fields and as the only field."""
    resp = client.patch(
        PROFILE,
        json={"fullName": "Aarav Sharma FR22", "phone": "9100000001"},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200, f"PATCH /profile (with phone) -> {resp.status_code}"
    db = profile_fields(service, aarav_profile_guard)
    assert db["phone"] == AARAV_SEED_PHONE, (
        f"FR-22 violation: DB phone changed to {db['phone']!r}"
    )
    assert db["full_name"] == "Aarav Sharma FR22"
    assert resp.json()["phone"] == AARAV_SEED_PHONE, "response must echo the unchanged phone"

    resp = client.patch(PROFILE, json={"phone": "9100000002"}, headers=bearer(aarav_token))
    assert resp.status_code == 200, f"PATCH /profile (phone only) -> {resp.status_code}"
    db = profile_fields(service, aarav_profile_guard)
    assert db["phone"] == AARAV_SEED_PHONE, (
        f"FR-22 violation: phone-only PATCH changed DB phone to {db['phone']!r}"
    )
    assert db["full_name"] == "Aarav Sharma FR22", "phone-only PATCH must not touch other fields"


@pytest.mark.parametrize("bad", ["", "   "])
def test_patch_profile_blank_full_name_400(
    client, service, aarav_token, aarav_profile_guard, bad
) -> None:
    resp = client.patch(PROFILE, json={"fullName": bad}, headers=bearer(aarav_token))
    assert resp.status_code == 400, (
        f"PATCH /profile fullName={bad!r} -> {resp.status_code}, expected 400"
    )
    body = resp.json()
    assert isinstance(body.get("detail"), str) and body["detail"]
    db = profile_fields(service, aarav_profile_guard)
    assert db["full_name"] == AARAV_SEED_FULL_NAME, (
        f"a rejected name must not be persisted, DB now {db['full_name']!r}"
    )


def test_patch_profile_empty_body_is_noop(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    resp = client.patch(PROFILE, json={}, headers=bearer(aarav_token))
    assert resp.status_code == 200, f"PATCH /profile {{}} -> {resp.status_code}"
    body = resp.json()
    assert_user_shape(body, user_id=aarav_profile_guard, email=AARAV_EMAIL)
    assert body["fullName"] == AARAV_SEED_FULL_NAME
    assert body["college"] == AARAV_SEED_COLLEGE
    db = profile_fields(service, aarav_profile_guard)
    assert db["full_name"] == AARAV_SEED_FULL_NAME and db["college"] == AARAV_SEED_COLLEGE, (
        "empty body must be a no-op on the DB"
    )


# ============================================================================
# 7. PUT /api/profile/categories (FR-23) + FR-10 integration
# ============================================================================

def test_put_categories_valid_slugs_persist(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    seeded = (
        service.table("categories")
        .select("slug")
        .in_("slug", ["art-craft", "calculators"])
        .execute()
        .data
    )
    slugs = sorted(row["slug"] for row in seeded)
    assert len(slugs) == 2, "seed must contain art-craft and calculators"

    resp = client.put(
        PROFILE_CATEGORIES, json={"categorySlugs": slugs}, headers=bearer(aarav_token)
    )
    assert resp.status_code == 200, f"PUT /profile/categories -> {resp.status_code}"
    body = resp.json()
    assert_user_shape(body, user_id=aarav_profile_guard, email=AARAV_EMAIL)

    db = profile_fields(service, aarav_profile_guard)
    assert set(db["category_picks"]) == set(slugs) and len(db["category_picks"]) == len(slugs), (
        f"DB category_picks must be the picked slugs, got {db['category_picks']!r}"
    )
    assert all(s in {"art-craft", "calculators"} for s in db["category_picks"])


def test_put_categories_empty_list_400(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    resp = client.put(PROFILE_CATEGORIES, json={"categorySlugs": []}, headers=bearer(aarav_token))
    assert resp.status_code == 400, (
        f"PUT /profile/categories [] -> {resp.status_code}, expected 400"
    )
    assert isinstance(resp.json().get("detail"), str)
    db = profile_fields(service, aarav_profile_guard)
    assert db["category_picks"] == AARAV_SEED_PICKS, (
        f"a rejected [] must not change picks, DB now {db['category_picks']!r}"
    )


def test_put_categories_unknown_and_missing_rejected(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    """Unknown slugs -> 400 (whole list rejected, DB unchanged); missing
    categorySlugs key -> 422; a mixed valid+unknown list is also 400."""
    resp = client.put(
        PROFILE_CATEGORIES, json={"categorySlugs": ["bogus-cat-xyz"]}, headers=bearer(aarav_token)
    )
    assert resp.status_code == 400, (
        f"unknown slug -> {resp.status_code}, expected 400"
    )
    assert isinstance(resp.json().get("detail"), str)

    resp = client.put(
        PROFILE_CATEGORIES,
        json={"categorySlugs": ["art-craft", "bogus-cat-xyz"]},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 400, (
        f"mixed valid+unknown slugs -> {resp.status_code}, expected 400"
    )

    resp = client.put(PROFILE_CATEGORIES, json={}, headers=bearer(aarav_token))
    assert resp.status_code == 422, f"missing categorySlugs -> {resp.status_code}, expected 422"

    db = profile_fields(service, aarav_profile_guard)
    assert db["category_picks"] == AARAV_SEED_PICKS, (
        f"rejected PUTs must not change picks, DB now {db['category_picks']!r}"
    )


def test_put_categories_duplicates_handled_sensibly(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    """Duplicates (and padded whitespace) in the list are deduped or accepted —
    whatever is stored must be sensible: only the real slug, stripped, non-empty."""
    resp = client.put(
        PROFILE_CATEGORIES,
        json={"categorySlugs": ["notebooks", "notebooks", "  notebooks  "]},
        headers=bearer(aarav_token),
    )
    assert resp.status_code == 200, (
        f"duplicate slugs -> {resp.status_code}, expected 200 (dedupe-or-accept)"
    )
    db = profile_fields(service, aarav_profile_guard)
    stored = db["category_picks"]
    assert set(stored) == {"notebooks"}, (
        f"stored picks must contain only the requested slug, got {stored!r}"
    )
    assert all(s == s.strip() and s for s in stored), (
        f"stored picks must be stripped and non-empty, got {stored!r}"
    )


def test_category_picks_drive_personalized_feed(
    client, service, aarav_token, aarav_profile_guard
) -> None:
    """FR-10 integration: after re-picking ONLY art-craft, aarav's personalized
    feed tops out with art-craft products (views wiped for determinism —
    sanctioned demo-account reset, same as the T3a suite)."""
    service.table("product_views").delete().eq("user_id", aarav_profile_guard).execute()

    resp = client.put(
        PROFILE_CATEGORIES, json={"categorySlugs": ["art-craft"]}, headers=bearer(aarav_token)
    )
    assert resp.status_code == 200, f"PUT /profile/categories -> {resp.status_code}"
    db = profile_fields(service, aarav_profile_guard)
    assert db["category_picks"] == ["art-craft"], f"DB picks: {db['category_picks']!r}"

    feed = client.get(FEED, headers=bearer(aarav_token))
    assert feed.status_code == 200, f"feed (aarav) -> {feed.status_code}"
    items = feed.json()
    assert items, "personalized feed must not be empty"
    assert items[0]["category"] == "art-craft", (
        f"top feed item must come from the user's only pick 'art-craft', "
        f"got {items[0]['category']!r}"
    )
    assert_product_shape(items[0], discounted=True)  # aarav is student-verified (FR-8)
    top = {items[i]["category"] for i in range(min(3, len(items)))}
    assert top == {"art-craft"}, (
        f"all seeded art-craft products (score 10) must outrank unpicked (score 0) "
        f"categories, top-3 categories were {top}"
    )


# ============================================================================
# 8. /api/auth/me consistency after a profile PATCH
# ============================================================================

def test_me_reflects_profile_patch(client, aarav_token, aarav_profile_guard) -> None:
    new_name, new_college = "Aarav Sharma (ME Check)", "IIT Patna ME Campus"
    patched = client.patch(
        PROFILE, json={"fullName": new_name, "college": new_college}, headers=bearer(aarav_token)
    )
    assert patched.status_code == 200, f"PATCH /profile -> {patched.status_code}"

    me = client.get(ME, headers=bearer(aarav_token))
    assert me.status_code == 200, f"GET /auth/me -> {me.status_code}"
    body = me.json()
    assert_user_shape(body, user_id=aarav_profile_guard, email=AARAV_EMAIL)
    assert body["fullName"] == new_name, f"/me fullName stale: {body['fullName']!r}"
    assert body["college"] == new_college, f"/me college stale: {body['college']!r}"


# ============================================================================
# Bonus (T3b acceptance): first address becomes default for a fresh user
# ============================================================================

def test_first_address_becomes_default_for_new_user(
    client, service, fresh_phone, qa_registry, monkeypatch, address_tracker
) -> None:
    """The first-address rule DOES apply to a user with zero addresses (T3b
    acceptance): first POST -> default; second -> not; promotion works; deleting
    the default falls back to the remaining one."""
    patch_auto_confirm(monkeypatch)
    creds = register_confirmed_user(client, service, qa_registry, fresh_phone, monkeypatch)
    session = login_tokens(client, creds["email"])
    headers = bearer(session["accessToken"])

    first = client.post(
        ADDRESSES,
        json=qa_address_payload(label=f"{QA_ADDRESS_LABEL_PREFIX} First", fullName="QA T3b User"),
        headers=headers,
    )
    assert first.status_code == 200, f"first POST /addresses -> {first.status_code}"
    second = client.post(
        ADDRESSES,
        json=qa_address_payload(label=f"{QA_ADDRESS_LABEL_PREFIX} Second", fullName="QA T3b User"),
        headers=headers,
    )
    assert second.status_code == 200, f"second POST /addresses -> {second.status_code}"
    address_tracker.extend([first.json()["id"], second.json()["id"]])

    assert first.json()["isDefault"] is True, "the user's FIRST address must become default"
    assert second.json()["isDefault"] is False, "a later address must not steal default"

    rows = client.get(ADDRESSES, headers=headers).json()
    assert len(rows) == 2 and single_default_ids(rows) == [first.json()["id"]]

    promoted = client.patch(default_url(second.json()["id"]), headers=headers)
    assert promoted.status_code == 200 and promoted.json()["isDefault"] is True
    rows = client.get(ADDRESSES, headers=headers).json()
    assert single_default_ids(rows) == [second.json()["id"]], "only one default after promotion"

    removed = client.delete(address_url(second.json()["id"]), headers=headers)
    assert removed.status_code == 200 and removed.json() == {"ok": True}
    rows = client.get(ADDRESSES, headers=headers).json()
    assert len(rows) == 1 and rows[0]["id"] == first.json()["id"], "one address must remain"
    assert rows[0]["isDefault"] is True, "the remaining address must inherit the default"


# ============================================================================
# 9. End-of-file pristine check — the seeded state must be exactly restored
# ============================================================================

def test_seeded_state_pristine_after_profile_suite(service, aarav_id, priya_id) -> None:
    """Runs last (file order): aarav's profile fields/picks and both demo users'
    address books must be EXACTLY the seed values — proves the suite above
    leaves no rows behind and re-runs stay green."""
    profile = profile_fields(service, aarav_id)
    assert profile["full_name"] == AARAV_SEED_FULL_NAME, (
        f"aarav full_name not restored: {profile['full_name']!r}"
    )
    assert profile["college"] == AARAV_SEED_COLLEGE, (
        f"aarav college not restored: {profile['college']!r}"
    )
    assert profile["phone"] == AARAV_SEED_PHONE
    assert profile["category_picks"] == AARAV_SEED_PICKS, (
        f"aarav picks not restored: {profile['category_picks']!r}"
    )

    aarav_rows = db_addresses(service, aarav_id)
    assert len(aarav_rows) == 2, f"aarav must end with his 2 seeded addresses, got {len(aarav_rows)}"
    assert {r["label"] for r in aarav_rows} == AARAV_SEED_ADDRESS_LABELS
    assert sum(bool(r["is_default"]) for r in aarav_rows) == 1, "exactly one default"
    assert not [r for r in aarav_rows if r["label"].startswith(QA_ADDRESS_LABEL_PREFIX)], (
        "QA address rows were left behind"
    )

    priya_rows = db_addresses(service, priya_id)
    assert len(priya_rows) == 1, f"priya must end with her 1 seeded address, got {len(priya_rows)}"
    assert priya_rows[0]["label"] == "Home" and priya_rows[0]["is_default"] is True
    assert not [r for r in priya_rows if r["label"].startswith(QA_ADDRESS_LABEL_PREFIX)], (
        "QA address rows were left behind for priya"
    )
