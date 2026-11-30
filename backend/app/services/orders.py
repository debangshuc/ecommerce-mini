"""Order placement + money math (FR-9, FR-17–FR-19, FR-25; specs/02 RPC contract).

Deep module, small interface:
  create_order(buyer_id, verified, body) -> full order payload (frontend Order shape)
  list_orders(buyer_id)                  -> [order payload], newest first

Money rules (FR-9, Decimal + ROUND_HALF_UP — never float round()):
  subtotal        = Σ(original price × qty)                     (pre-discount)
  unit discount   = price − roundHalfUp(price × (1 − pct/100))  (verified buyers only)
  discount_amount = Σ(unit discount × qty)
  delivery        = 0 if post-discount subtotal ≥ FREE_DELIVERY_THRESHOLD else DELIVERY_CHARGE
  total           = subtotal − discount_amount + delivery_charge

The amounts are computed here and passed to the `place_order` RPC, which — in a
single transaction — re-validates stock and prices, inserts the order + item
snapshots, and applies the popularity bump. Error contract (specs/02):
`OUT_OF_STOCK:<product_id>` and `PRICE_CHANGED:<product_id>` → mapped to 409.
"""

import uuid as _uuid
from decimal import ROUND_HALF_UP, Decimal

from postgrest.exceptions import APIError

from app.core.config import get_settings
from app.services.supabase import get_service_client

PAYMENT_METHODS = ("Cash on Delivery", "UPI on Delivery")
_CENT = Decimal("0.01")


class OrderError(Exception):
    """Client-side order problem — mapped to 400 by the router."""


class ProductNotFoundInOrder(OrderError):
    """A requested product does not exist — mapped to 404."""


class OrderConflict(Exception):
    """RPC error contract: OUT_OF_STOCK:<id> / PRICE_CHANGED:<id> — mapped to 409."""


def _d(value) -> Decimal:
    return Decimal(str(value))


def _money(value: Decimal) -> float:
    return float(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def _unit_paid_price(price, verified: bool) -> Decimal:
    """Price the buyer actually pays per unit (FR-8)."""
    price = _d(price)
    if not verified:
        return price
    pct = Decimal(get_settings().student_discount_percent)
    return (price * (Decimal(1) - pct / Decimal(100))).quantize(_CENT, rounding=ROUND_HALF_UP)


def compute_money(lines: list[dict], verified: bool) -> dict:
    """lines: [{"product": row, "quantity": int}] → FR-9 amounts."""
    subtotal = Decimal("0")
    discount = Decimal("0")
    for line in lines:
        price = _d(line["product"]["price"])
        qty = _d(line["quantity"])
        subtotal += price * qty
        if verified:
            discount += (price - _unit_paid_price(price, True)) * qty
    discount = discount.quantize(_CENT, rounding=ROUND_HALF_UP)
    post_discount = subtotal - discount
    threshold = _d(get_settings().free_delivery_threshold)
    delivery = Decimal("0") if post_discount >= threshold else _d(get_settings().delivery_charge)
    return {
        "subtotal": subtotal,
        "discount_amount": discount,
        "delivery_charge": delivery,
        "total": post_discount + delivery,
    }


def _resolve_shipping_address(sb, buyer_id: str, body) -> str:
    if body.address_id:
        try:
            _uuid.UUID(body.address_id)
        except (ValueError, AttributeError, TypeError):
            raise OrderError("Invalid addressId")
        rows = (
            sb.table("addresses")
            .select("*")
            .eq("user_id", buyer_id)
            .eq("id", body.address_id)
            .limit(1)
            .execute()
            .data
        )
        if not rows:
            raise OrderError("Address not found")
        address = rows[0]
    elif body.address:
        address = body.address.model_dump()
    else:
        raise OrderError("Provide an addressId or an inline address")
    return (
        f"{address['full_name']}, {address['phone']}, {address['line1']}, "
        f"{address['city']}, {address['state']} - {address['pincode']}"
    )


def create_order(buyer_id: str, verified: bool, body) -> dict:
    sb = get_service_client()

    if not body.items:
        raise OrderError("Add at least one item to the order")
    for item in body.items:
        if item.quantity < 1:
            raise OrderError("Quantity must be at least 1")
    if body.payment_method not in PAYMENT_METHODS:
        raise OrderError(f"paymentMethod must be one of: {', '.join(PAYMENT_METHODS)}")
    shipping = _resolve_shipping_address(sb, buyer_id, body)

    # Merge duplicate lines for VALIDATION only (a cart may contain the same
    # product twice — stock must be checked against the COMBINED quantity, or a
    # 3+3 split against stock 4 dies as a generic error instead of 409,
    # audited: duplicate-line gap). The ORIGINAL lines go to the RPC so
    # order_items preserves the cart's line structure (pinned by the QA suite).
    merged: dict[str, int] = {}
    for item in body.items:
        try:
            _uuid.UUID(item.product_id)
        except (ValueError, AttributeError, TypeError):
            raise ProductNotFoundInOrder(item.product_id)
        merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity

    # Resolve + validate every product (FR-25 self-purchase; sold/stock pre-check —
    # the RPC re-validates under lock, specs/02).
    rows = sb.table("products").select("*").in_("id", list(merged)).execute().data
    by_id = {row["id"]: row for row in rows}
    for product_id, quantity in merged.items():
        product = by_id.get(product_id)
        if product is None:
            raise ProductNotFoundInOrder(product_id)
        if product["seller_id"] == buyer_id:
            raise OrderError("You cannot buy your own listing")
        if product["is_sold"] or product["stock"] < quantity:
            raise OrderConflict(f"OUT_OF_STOCK:{product['id']}")
    lines = [{"product": by_id[item.product_id], "quantity": item.quantity} for item in body.items]

    money = compute_money(lines, verified)
    rpc_items = [
        {
            "product_id": line["product"]["id"],
            "quantity": line["quantity"],
            "expected_unit_price": float(line["product"]["price"]),
        }
        for line in lines
    ]

    try:
        res = sb.rpc("place_order", {
            "p_buyer_id": buyer_id,
            "p_items": rpc_items,
            "p_subtotal": float(money["subtotal"]),
            "p_discount_amount": float(money["discount_amount"]),
            "p_delivery_charge": float(money["delivery_charge"]),
            "p_total": float(money["total"]),
            "p_payment_method": body.payment_method,
            "p_shipping_address": shipping,
        }).execute()
    except APIError as exc:
        message = str(exc)
        if "OUT_OF_STOCK" in message or "PRICE_CHANGED" in message:
            raise OrderConflict(message) from exc
        raise OrderError("Could not place the order — try again") from exc

    order_id = res.data["order_id"]
    return get_order(buyer_id, order_id)


def _order_payload(order: dict, items: list[dict]) -> dict:
    """Frontend `Order` shape + additive discountAmount (specs/07 ruling)."""
    return {
        "id": order["id"],
        "date": order["created_at"],
        "status": order["status"],
        "items": [
            {
                "productId": item["product_id"],
                "name": item["name"],
                "image": item["image"],
                "price": float(item["unit_price"]),  # original price per unit (FR-9)
                "quantity": item["quantity"],
            }
            for item in items
        ],
        "subtotal": float(order["subtotal"]),
        "discountAmount": float(order["discount_amount"]),
        "deliveryCharge": float(order["delivery_charge"]),
        "total": float(order["total"]),
        "paymentMethod": order["payment_method"],
        "shippingAddress": order["shipping_address"],
    }


def get_order(buyer_id: str, order_id: str) -> dict:
    sb = get_service_client()
    orders = (
        sb.table("orders").select("*").eq("id", order_id).eq("buyer_id", buyer_id).limit(1).execute().data
    )
    if not orders:
        raise OrderError("Order not found")
    items = sb.table("order_items").select("*").eq("order_id", order_id).execute().data
    return _order_payload(orders[0], items)


def list_orders(buyer_id: str) -> list[dict]:
    sb = get_service_client()
    orders = (
        sb.table("orders")
        .select("*")
        .eq("buyer_id", buyer_id)
        .order("created_at", desc=True)
        .execute()
        .data
    )
    if not orders:
        return []
    items = (
        sb.table("order_items")
        .select("*")
        .in_("order_id", [o["id"] for o in orders])
        .execute()
        .data
    )
    by_order: dict[str, list[dict]] = {}
    for item in items:
        by_order.setdefault(item["order_id"], []).append(item)
    return [_order_payload(order, by_order.get(order["id"], [])) for order in orders]
