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
        "isSold": bool(row.get("is_sold")),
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


# --- Selling (T4, FR-14–FR-16) ----------------------------------------------

BASE_POPULARITY = 5


def validate_create(data) -> None:
    """FR-14 limits on create: price > 0 and ≤ 100000 (at paisa precision —
    a price that rounds to ₹0.00 in numeric(10,2) is invalid); stock 1–999;
    name ≤ 120 chars; description ≤ 2000 chars."""
    if not (0 < data.price <= 100000) or round(data.price, 2) <= 0:
        raise ValueError("Price must be greater than 0 and at most ₹100000")
    if not (1 <= data.stock <= 999):
        raise ValueError("Stock must be between 1 and 999")
    _validate_text(data.name, data.description)


def validate_update(patch: dict) -> None:
    """FR-14 limits on edit; stock may reach 0 (mark-sold / sold-out)."""
    if "price" in patch and (not (0 < patch["price"] <= 100000) or round(patch["price"], 2) <= 0):
        raise ValueError("Price must be greater than 0 and at most ₹100000")
    if "stock" in patch and not (0 <= patch["stock"] <= 999):
        raise ValueError("Stock must be between 0 and 999")
    _validate_text(patch.get("name"), patch.get("description"))


def _validate_text(name: str | None, description: str | None) -> None:
    if name is not None:
        if not name.strip():
            raise ValueError("Name cannot be empty")
        if len(name) > 120:
            raise ValueError("Name must be at most 120 characters")
    if description is not None and len(description) > 2000:
        raise ValueError("Description must be at most 2000 characters")


def _category_exists(category_slug: str) -> bool:
    rows = (
        get_service_client()
        .table("categories")
        .select("slug")
        .eq("slug", category_slug)
        .limit(1)
        .execute()
        .data
    )
    return bool(rows)


def create_product(seller_id: str, data) -> dict:
    """FR-14/FR-16: validated listing goes live immediately with a small
    popularity base so it isn't invisible in the feed."""
    validate_create(data)
    if not _category_exists(data.category_slug):
        raise ValueError(f"Unknown category: {data.category_slug}")
    images = data.images or ([data.image] if data.image else [])
    row = {
        "seller_id": seller_id,
        "name": data.name.strip(),
        "description": data.description.strip(),
        "price": data.price,
        "category_slug": data.category_slug,
        "image": data.image,
        "images": images,
        "stock": data.stock,
        "brand": (data.brand or "").strip() or None,
        "tags": data.tags or [],
        "popularity": BASE_POPULARITY,
    }
    return get_service_client().table("products").insert(row).execute().data[0]


def update_product(product: dict, patch: dict) -> dict:
    """FR-15: apply a validated subset to the seller's own listing."""
    updates = dict(patch)
    if "name" in updates:
        updates["name"] = updates["name"].strip()
    if "description" in updates:
        updates["description"] = updates["description"].strip()
    if updates:
        return (
            get_service_client()
            .table("products")
            .update(updates)
            .eq("id", product["id"])
            .execute()
            .data[0]
        )
    return product


def delete_product(product_id: str) -> None:
    """FR-15: hard delete — historical orders survive (order_items ON DELETE SET NULL)."""
    get_service_client().table("products").delete().eq("id", product_id).execute()


def my_listings(user_id: str, verified: bool) -> list[dict]:
    """FR-15: the seller's own listings in any state + per-listing viewCount (Stretch)."""
    rows = (
        get_service_client()
        .table("products")
        .select("*")
        .eq("seller_id", user_id)
        .order("created_at", desc=True)
        .execute()
        .data
    )
    counts: dict[str, int] = {}
    if rows:
        views = (
            get_service_client()
            .table("product_views")
            .select("product_id")
            .in_("product_id", [r["id"] for r in rows])
            .execute()
            .data
        )
        for view in views:
            counts[view["product_id"]] = counts.get(view["product_id"], 0) + 1
    out = []
    for row in rows:
        item = serialize_product(row, verified)
        item["viewCount"] = counts.get(row["id"], 0)
        out.append(item)
    return out
