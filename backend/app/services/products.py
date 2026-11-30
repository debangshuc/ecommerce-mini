"""Product catalog queries + serialization (FR-8, FR-12, FR-13, FR-16, FR-26).

Small interface:
  serialize_product(row, verified)      -> frontend Product shape (camelCase)
  get_product_row(product_id)           -> raw row or None (sold/zero-stock included)
  list_products(...)                    -> (serialized items, total)
  record_product_view(product_id, user) -> atomic view insert + popularity bump (RPC)
"""

import logging

from postgrest.exceptions import APIError

from app.services.discount import discounted_price
from app.services.supabase import get_service_client

logger = logging.getLogger("campuscart.catalog")

SORTS = {"popularity": ("popularity", True), "price-asc": ("price", False),
         "price-desc": ("price", True), "name-asc": ("name", False)}


def serialize_product(row: dict, verified: bool) -> dict:
    """Frontend `Product` shape — frontend types are the contract (specs/03)."""
    out = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "price": float(row["price"]),
        "category": row["category_slug"],
        "image": row["image"],
        "images": row.get("images") or [row["image"]],
        "stock": row["stock"],
        "rating": float(row.get("rating") or 0),
        "reviewCount": row.get("review_count") or 0,
        "popularity": row.get("popularity") or 0,
    }
    if row.get("brand"):
        out["brand"] = row["brand"]
    if row.get("tags"):
        out["tags"] = row["tags"]
    if verified:  # FR-8: discountedPrice only for student-verified requesters
        out["discountedPrice"] = discounted_price(row["price"])
    return out


def get_product_row(product_id: str) -> dict | None:
    """Returned even when sold or zero-stock (FR-16 ruling)."""
    rows = (
        get_service_client()
        .table("products")
        .select("*")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def _search_tokens(q: str | None) -> list[str]:
    tokens = []
    for token in (q or "").split():
        token = token.replace("%", "").replace(",", "").strip()
        if token:
            tokens.append(token)
    return tokens


def list_products(*, q: str | None, category: str | None, sort: str,
                  seller_id: str | None, seller_is_self: bool,
                  limit: int, offset: int, verified: bool) -> tuple[list[dict], int]:
    sb = get_service_client()

    def build():
        query = sb.table("products").select("*", count="exact")
        # FR-13: token-AND search over name + description — every token must
        # match at least one field (mirrors the existing shop search).
        for token in _search_tokens(q):
            query = query.or_(f"name.ilike.*{token}*,description.ilike.*{token}*")
        if category:
            query = query.eq("category_slug", category)
        if seller_id:
            query = query.eq("seller_id", seller_id)
        # FR-16 ruling: sold + zero-stock items are hidden from /products entirely,
        # except a seller browsing their own items (seller_id = self).
        if not (seller_id and seller_is_self):
            query = query.eq("is_sold", False).gt("stock", 0)
        column, descending = SORTS[sort]
        return query.order(column, desc=descending).order("id")  # deterministic ties

    try:
        res = build().range(offset, offset + limit - 1).execute()
    except APIError as exc:
        # A benign page past the end (offset > total) makes PostgREST refuse the
        # range (PGRST103) — return an empty page with the true total, not a 500.
        if "PGRST103" not in str(exc) and "not satisfiable" not in str(exc).lower():
            raise
        res = build().limit(0).execute()
        return [], res.count or 0
    return [serialize_product(r, verified) for r in res.data], res.count or 0


def similar_products(product: dict, verified: bool, limit: int = 8) -> list[dict]:
    """FR-12: up to 8 other in-stock products in the same category, by popularity."""
    rows = (
        get_service_client()
        .table("products")
        .select("*")
        .eq("category_slug", product["category_slug"])
        .neq("id", product["id"])
        .eq("is_sold", False)
        .gt("stock", 0)
        .order("popularity", desc=True)
        .order("rating", desc=True)
        .order("id")
        .limit(limit)
        .execute()
        .data
    )
    return [serialize_product(r, verified) for r in rows]


def record_product_view(product_id: str, user_id: str) -> None:
    """FR-11 + FR-26: one atomic Postgres call inserts the view and bumps popularity.
    Best-effort — view tracking must never break the detail page."""
    try:
        get_service_client().rpc(
            "record_product_view",
            {"p_product_id": product_id, "p_user_id": user_id},
        ).execute()
    except Exception as exc:  # noqa: BLE001 - never break the detail page
        logger.warning("view recording failed: %s", exc)
