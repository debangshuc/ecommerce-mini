"""Shared helpers for the T5 (orders/checkout) adversarial tests.

Additive to the T2a/T2b/T3/T4 suites — no existing test file or production
code is touched.

Secrets discipline: seeded credentials are the public demo values from
seed.py; tokens are used in-process and never printed; assertion messages
carry status codes, payload key shapes and money values only — never auth
bodies or any .env value.

Cleanup model (task contract "orders cleaned up, stock restored, re-runs
green"):
- Every order created through the API is registered in the ``qa_orders``
  tracker; its order_items and orders rows are hard-deleted at teardown
  (service client, RLS bypass) even when a test fails mid-way.
- Every seeded product an ordering test touches is snapshotted (stock +
  popularity) BEFORE the order and restored to those exact values at
  teardown — the popularity bump (+5/unit, FR-26) is pure test residue once
  the order is deleted, so it is rolled back too.
- A module-scoped pristine snapshot of every seeded product this module
  exercises is compared after the whole file runs (final test) — proof the
  seeded rows survived byte-identical.
"""

from decimal import ROUND_HALF_UP, Decimal

import pytest
from fastapi.testclient import TestClient
from supabase import Client

from app.core.config import get_settings
from app.main import app
from t2b_helpers import LOGIN
from t3a_helpers import (
    AARAV_EMAIL,
    PRIYA_EMAIL,
    SEEDED_PASSWORD,
    bearer,
    product_by_name,
)

ORDERS = "/api/orders"

ROHAN_EMAIL = "rohan.verma@university.edu.in"  # seeded seller with no login

# Exact frontend `Order` / `OrderItem` key sets (specs/03: responses reuse the
# frontend type shapes; the RESOLVED ruling adds additive `discountAmount`).
ORDER_KEYS = {
    "id", "date", "status", "items", "subtotal", "discountAmount",
    "deliveryCharge", "total", "paymentMethod", "shippingAddress",
}
ORDER_ITEM_KEYS = {"productId", "name", "image", "price", "quantity"}
ORDER_SNAKE_FORBIDDEN = {
    "discount_amount", "delivery_charge", "payment_method",
    "shipping_address", "created_at", "buyer_id", "order_id",
}
ORDER_ITEM_SNAKE_FORBIDDEN = {"product_id", "unit_price", "order_id"}

VALID_PAYMENT_METHODS = ("Cash on Delivery", "UPI on Delivery")

# Seeded products this module exercises (seed.py prices/owners — asserted live
# in the tests, never trusted blindly). Buyers must never equal the seller.
UNDER_THRESHOLD_PRODUCT = "Mesh Desk Organiser"              # priya, 299.00
OVER_THRESHOLD_PRODUCT = "Hostel Starter Stationery Kit"     # priya, 449.00
PRE_POST_BOUNDARY_PRODUCT = "Classmate Mathematical Instrument Box"  # priya, 125.00
STOCK_TEST_PRODUCT = "Fevicol SH Adhesive 105g"              # priya, 45.00
DB_INTEGRITY_PRODUCT = "Cello Butterflow Highlighters - Pack of 5"  # priya, 85.00
ZERO_STOCK_PRODUCT = "Admit Card Holder + ID Tag"            # priya, 35.00
SELF_PURCHASE_PRODUCT = "Classmate Ruled Notebook 200 Pages" # aarav, 60.00
BOUNDARY_499_A = "Faber-Castell Textliner Set of 4"          # aarav, 99.00
BOUNDARY_499_B = "Apsara Platinum Pencils - Pack of 10"      # rohan, 40.00

PRISTINE_PRODUCT_NAMES = [
    UNDER_THRESHOLD_PRODUCT,
    OVER_THRESHOLD_PRODUCT,
    PRE_POST_BOUNDARY_PRODUCT,
    STOCK_TEST_PRODUCT,
    DB_INTEGRITY_PRODUCT,
    ZERO_STOCK_PRODUCT,
    SELF_PURCHASE_PRODUCT,
    BOUNDARY_499_A,
    BOUNDARY_499_B,
]

# Canonical inline address sent in order payloads (camelCase request shape).
INLINE_ADDRESS = {
    "fullName": "QA Buyer Aarav",
    "phone": "9876500011",
    "line1": "Flat 12, QA Testing Lane",
    "city": "Pune",
    "state": "Maharashtra",
    "pincode": "411014",
}


# ------------------------------------------------------------ FR-9 money math ----

def fr9_totals(lines: list[tuple], *, verified: bool) -> dict:
    """Independent FR-9 computation (Decimal + ROUND_HALF_UP, never round()).

    lines: [(unit_price, quantity), ...]. Returns Decimals:
    subtotal (pre-discount), discount, post (post-discount subtotal),
    delivery, total. Mirrors specs/01 FR-9 exactly and re-derives the
    delivery threshold from settings (post-discount basis).
    """
    settings = get_settings()
    pct = Decimal(str(settings.student_discount_percent))
    cent = Decimal("0.01")
    subtotal = Decimal("0")
    discount = Decimal("0")
    for price, qty in lines:
        price = Decimal(str(price))
        qty = Decimal(qty)
        subtotal += price * qty
        if verified:
            paid = (price * (Decimal(1) - pct / Decimal(100))).quantize(
                cent, rounding=ROUND_HALF_UP
            )
            discount += (price - paid) * qty
    discount = discount.quantize(cent, rounding=ROUND_HALF_UP)
    post = subtotal - discount
    threshold = Decimal(str(settings.free_delivery_threshold))
    delivery = Decimal("0") if post >= threshold else Decimal(str(settings.delivery_charge))
    return {
        "subtotal": subtotal,
        "discount": discount,
        "post": post,
        "delivery": delivery,
        "total": post + delivery,
    }


def assert_money(got, want: Decimal, label: str) -> None:
    """Paisa-exact money comparison tolerant of float repr (318.1 == 318.10)."""
    assert Decimal(str(got)) == want, (
        f"{label}: got {got!r}, want exactly {want}"
    )


# -------------------------------------------------------------- address text ----

def inline_address_text() -> str:
    """Exact shippingAddress string the service must build from INLINE_ADDRESS
    (backend/app/services/orders.py _resolve_shipping_address format)."""
    a = INLINE_ADDRESS
    return (
        f"{a['fullName']}, {a['phone']}, {a['line1']}, "
        f"{a['city']}, {a['state']} - {a['pincode']}"
    )


def format_db_address(address_row: dict) -> str:
    """Same format applied to a stored addresses row (addressId flow)."""
    return (
        f"{address_row['full_name']}, {address_row['phone']}, {address_row['line1']}, "
        f"{address_row['city']}, {address_row['state']} - {address_row['pincode']}"
    )


# ------------------------------------------------------------ payload builders ----

def order_payload(items: list[dict], payment_method: str = "Cash on Delivery",
                  **extra) -> dict:
    payload = {"items": items, "paymentMethod": payment_method}
    payload.update(extra)
    return payload


def line(product_id: str, quantity: int) -> dict:
    return {"productId": product_id, "quantity": quantity}


# ------------------------------------------------------------ shape assertions ----

def assert_order_shape(order: dict) -> None:
    """Exact camelCase key sets on the Order and every OrderItem — no extra
    keys, no snake_case leakage (specs/03 + specs/07 ruling)."""
    unexpected = set(order) - ORDER_KEYS
    assert not unexpected, f"unexpected extra keys in Order payload: {sorted(unexpected)}"
    missing = ORDER_KEYS - set(order)
    assert not missing, f"Order payload is missing keys: {sorted(missing)}"
    leaked = set(order) & ORDER_SNAKE_FORBIDDEN
    assert not leaked, f"snake_case keys leaked into Order payload: {sorted(leaked)}"
    for item in order["items"]:
        unexpected_i = set(item) - ORDER_ITEM_KEYS
        assert not unexpected_i, f"unexpected extra keys in OrderItem: {sorted(unexpected_i)}"
        missing_i = ORDER_ITEM_KEYS - set(item)
        assert not missing_i, f"OrderItem is missing keys: {sorted(missing_i)}"
        leaked_i = set(item) & ORDER_ITEM_SNAKE_FORBIDDEN
        assert not leaked_i, f"snake_case keys leaked into OrderItem: {sorted(leaked_i)}"


# ---------------------------------------------------------------- DB helpers ----

def owned_product(service: Client, name: str, seller_id: str) -> dict:
    """Fetch a seeded product by name and assert it is still owned by the
    expected seller — tests fail loudly on seed drift instead of mis-buying."""
    row = product_by_name(service, name)
    assert row["seller_id"] == seller_id, (
        f"seed drift: product {name!r} is no longer owned by the expected seller"
    )
    return row


def db_order_row(service: Client, order_id: str) -> dict | None:
    rows = (
        service.table("orders").select("*").eq("id", order_id).limit(1).execute().data
    )
    return rows[0] if rows else None


def db_order_items(service: Client, order_id: str) -> list[dict]:
    return (
        service.table("order_items")
        .select("*")
        .eq("order_id", order_id)
        .execute()
        .data
    )


def db_order_ids(service: Client, buyer_id: str) -> set[str]:
    rows = service.table("orders").select("id").eq("buyer_id", buyer_id).execute().data
    return {row["id"] for row in rows}


def db_order_rows_with_dates(service: Client, order_ids: list[str]) -> dict:
    if not order_ids:
        return {}
    rows = (
        service.table("orders")
        .select("id,created_at")
        .in_("id", order_ids)
        .execute()
        .data
    )
    return {row["id"]: row["created_at"] for row in rows}


def db_product_field(service: Client, product_id: str, field: str):
    rows = (
        service.table("products")
        .select(f"id,{field}")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"product {product_id} must exist"
    return rows[0][field]


def default_address(service: Client, user_id: str) -> dict:
    rows = (
        service.table("addresses")
        .select("*")
        .eq("user_id", user_id)
        .eq("is_default", True)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"user {user_id} must have a default seeded address"
    return rows[0]


# ------------------------------------------------------------------ tracker ----

class QaOrderTracker:
    """Registers orders created by a test + product snapshots to restore."""

    def __init__(self, service: Client):
        self.service = service
        self.order_ids: list[str] = []
        self._product_snapshots: dict[str, dict] = {}

    def snapshot_product(self, product_id: str) -> None:
        if product_id in self._product_snapshots:
            return
        rows = (
            self.service.table("products")
            .select("stock,popularity")
            .eq("id", product_id)
            .limit(1)
            .execute()
            .data
        )
        assert rows, f"cannot snapshot missing product {product_id}"
        self._product_snapshots[product_id] = {
            "stock": rows[0]["stock"],
            "popularity": rows[0]["popularity"],
        }

    def place(self, client: TestClient, token: str, payload: dict) -> dict:
        """POST /api/orders as ``token``; asserts 200 and registers the order
        for teardown. Returns the Order payload."""
        resp = client.post(ORDERS, json=payload, headers=bearer(token))
        assert resp.status_code == 200, (
            f"order create -> {resp.status_code} (body keys: "
            f"{sorted(resp.json()) if isinstance(resp.json(), dict) else type(resp.json()).__name__})"
        )
        body = resp.json()
        assert isinstance(body, dict) and "id" in body, "order response must carry an id"
        self.order_ids.append(body["id"])
        return body

    def cleanup(self) -> None:
        # Restore products first so the DB is consistent even if order deletion
        # then fails; every step is best-effort — teardown never masks a result.
        for pid, snap in self._product_snapshots.items():
            try:
                self.service.table("products").update(
                    {"stock": snap["stock"], "popularity": snap["popularity"]}
                ).eq("id", pid).execute()
            except Exception:
                pass
        for oid in self.order_ids:
            try:
                self.service.table("order_items").delete().eq("order_id", oid).execute()
            except Exception:
                pass
            try:
                self.service.table("orders").delete().eq("id", oid).execute()
            except Exception:
                pass


@pytest.fixture
def qa_orders(service: Client) -> QaOrderTracker:
    """Per-test tracker: restores snapshotted products and deletes every order
    (items first) created during the test — even on failure."""
    tracker = QaOrderTracker(service)
    yield tracker
    tracker.cleanup()


# --------------------------------------------------- module pristine snapshot ----

@pytest.fixture(scope="module")
def pristine_products(service: Client) -> dict:
    """Baseline of every seeded product this module exercises: stock,
    popularity, price, is_sold, seller_id. Compared after the whole file runs."""
    rows = (
        service.table("products")
        .select("id,name,price,stock,popularity,is_sold,seller_id")
        .in_("name", PRISTINE_PRODUCT_NAMES)
        .execute()
        .data
    )
    found = {row["name"] for row in rows}
    missing = set(PRISTINE_PRODUCT_NAMES) - found
    assert not missing, f"seeded products missing from DB: {sorted(missing)}"
    return {row["id"]: dict(row) for row in rows}


@pytest.fixture(autouse=True)
def _load_pristine_snapshot(pristine_products):
    """Autouse so the module-scoped snapshot is taken before the FIRST test in
    this module mutates anything (and reused by the final pristine check)."""
    yield


# --------------------------------------------- module-scoped auth (GoTrue 429) ----
# The suite runs against a SHARED live Supabase project: one password grant per
# test (~28 in this module alone) pushed the later T2b session tests into
# GoTrue 429 "Request rate limit reached". Two module-scoped logins keep the
# suite's GoTrue budget at its pre-T5 level; access tokens live ~1 h, the
# module finishes in well under that.

@pytest.fixture(scope="module")
def module_client():
    with TestClient(app) as test_client:
        yield test_client


def _module_login(module_client, email: str) -> str:
    resp = module_client.post(LOGIN, json={"email": email, "password": SEEDED_PASSWORD})
    assert resp.status_code == 200, f"seeded module login -> {resp.status_code}"
    return resp.json()["accessToken"]


@pytest.fixture(scope="module")
def aarav_token_m(module_client) -> str:
    """Seeded aarav login, once per module (student-verified buyer)."""
    return _module_login(module_client, AARAV_EMAIL)


@pytest.fixture(scope="module")
def priya_token_m(module_client) -> str:
    """Seeded priya login, once per module (non-verified buyer)."""
    return _module_login(module_client, PRIYA_EMAIL)
