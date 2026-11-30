"""Personalized feed (FR-10, FR-26).

Explainable scoring (viva-friendly):
  +10 per category picked at registration
  +5 * 0.9^rank for each of the user's last 20 viewed product categories
    (most recent view first — recency-weighted)
Ties break by popularity, then name. Signed-out users get the popularity
fallback. Sold/zero-stock items are never in the feed (FR-16).
"""

from app.services.products import serialize_product
from app.services.supabase import get_service_client

PICK_WEIGHT = 10.0
VIEW_WEIGHT = 5.0
VIEW_DECAY = 0.9
VIEW_WINDOW = 20


def personalized_feed(profile: dict | None, verified: bool, limit: int) -> list[dict]:
    sb = get_service_client()
    candidates = (
        sb.table("products")
        .select("*")
        .eq("is_sold", False)
        .gt("stock", 0)
        .execute()
        .data
    )

    if not profile:
        candidates.sort(key=lambda r: (-(r.get("popularity") or 0), r["name"]))
        return [serialize_product(r, verified) for r in candidates[:limit]]

    scores: dict[str, float] = {}
    for slug in profile.get("category_picks") or []:
        scores[slug] = scores.get(slug, 0.0) + PICK_WEIGHT

    views = (
        sb.table("product_views")
        .select("viewed_at,products(category_slug)")
        .eq("user_id", profile["id"])
        .order("viewed_at", desc=True)
        .limit(VIEW_WINDOW)
        .execute()
        .data
    )
    for index, view in enumerate(views):
        slug = (view.get("products") or {}).get("category_slug")
        if slug:
            scores[slug] = scores.get(slug, 0.0) + VIEW_WEIGHT * (VIEW_DECAY ** index)

    candidates.sort(key=lambda r: (
        -scores.get(r["category_slug"], 0.0),
        -(r.get("popularity") or 0),
        r["name"],
    ))
    return [serialize_product(r, verified) for r in candidates[:limit]]
