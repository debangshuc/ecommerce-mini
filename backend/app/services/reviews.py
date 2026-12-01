"""Reviews service (specs/03 reviews section; FR-20/FR-21).

Buyer-only reviews (FR-20): a verified purchase is a `Delivered` order
containing the product — the fulfilment ladder's terminal fulfilled state
(Processing → Shipped → Out for Delivery → Delivered; `Cancelled` never
counts). `rating`/`review_count` are maintained by the recompute_product_rating
RPC (service-role EXECUTE only, schema.sql) after each insert (FR-21)."""

from postgrest.exceptions import APIError

from app.services.supabase import get_service_client

DELIVERED = "Delivered"
MAX_COMMENT_LENGTH = 1000


class ReviewError(Exception):
    """Carries an HTTP status + user-facing message to the router."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def list_reviews(product_id: str) -> list[dict]:
    """Newest-first reviews for a product (public data, specs/03 GET shape).
    A well-formed id with no product is a 404, like the detail endpoint."""
    sb = get_service_client()
    product = (
        sb.table("products")
        .select("id")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    if not product:
        raise ReviewError(404, "Product not found")
    rows = (
        sb.table("reviews")
        .select("id, rating, comment, created_at, profiles(full_name)")
        .eq("product_id", product_id)
        .order("created_at", desc=True)
        .execute()
        .data
    )
    return [
        {
            "id": row["id"],
            "user_name": (row.get("profiles") or {}).get("full_name") or "Student",
            "rating": row["rating"],
            "comment": row.get("comment"),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def _is_verified_buyer(user_id: str, product_id: str) -> bool:
    """An order containing this product, belonging to the user, Delivered."""
    sb = get_service_client()
    items = (
        sb.table("order_items")
        .select("order_id")
        .eq("product_id", product_id)
        .execute()
        .data
    )
    if not items:
        return False
    order_ids = [row["order_id"] for row in items]
    delivered = (
        sb.table("orders")
        .select("id")
        .in_("id", order_ids)
        .eq("buyer_id", user_id)
        .eq("status", DELIVERED)
        .limit(1)
        .execute()
        .data
    )
    return bool(delivered)


def create_review(
    *, user_id: str, full_name: str, product_id: str, rating: int, comment: str | None
) -> dict:
    """Validate + insert a review, then recompute the product rating (FR-21).
    Raises ReviewError with 400/403/404/409 for the router to map."""
    if not isinstance(rating, int) or isinstance(rating, bool) or not 1 <= rating <= 5:
        raise ReviewError(400, "Rating must be between 1 and 5")
    text = (comment or "").strip()
    if len(text) > MAX_COMMENT_LENGTH:
        raise ReviewError(400, f"Comment must be at most {MAX_COMMENT_LENGTH} characters")

    sb = get_service_client()

    product = (
        sb.table("products")
        .select("id")
        .eq("id", product_id)
        .limit(1)
        .execute()
        .data
    )
    if not product:
        raise ReviewError(404, "Product not found")

    existing = (
        sb.table("reviews")
        .select("id")
        .eq("product_id", product_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
    )
    if existing:
        raise ReviewError(409, "You already reviewed this product")

    if not _is_verified_buyer(user_id, product_id):
        raise ReviewError(
            403,
            "Only buyers with a delivered order of this product can review it",
        )

    try:
        row = (
            sb.table("reviews")
            .insert({
                "product_id": product_id,
                "user_id": user_id,
                "rating": rating,
                "comment": text or None,
            })
            .execute()
            .data
        )[0]
    except APIError as exc:
        # The unique (product_id, user_id) constraint is the race backstop.
        blob = str(exc)
        if "duplicate key" in blob.lower() or "23505" in blob:
            raise ReviewError(409, "You already reviewed this product") from exc
        raise

    sb.rpc("recompute_product_rating", {"p_product_id": product_id}).execute()

    return {
        "id": row["id"],
        "user_name": full_name,
        "rating": rating,
        "comment": text or None,
        "created_at": row["created_at"],
    }
