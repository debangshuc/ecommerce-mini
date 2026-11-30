"""Catalog router — thin: parse query, delegate to services, map errors (specs/03).

Optional-auth endpoints (specs/03 conventions): an invalid/expired token is
treated as anonymous — no 401 — but a valid one adds discountedPrice (FR-8)
and records product views (FR-11)."""

import uuid as _uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_optional_user
from app.schemas.catalog import CategoryOut, ProductListResponse, ProductOut
from app.services.products import (
    SORTS,
    get_product_row,
    list_products,
    record_product_view,
    serialize_product,
    similar_products,
)
from app.services.profile import is_student_verified
from app.services.supabase import get_service_client

router = APIRouter(tags=["catalog"])


def _verified(current: dict | None) -> bool:
    return bool(current) and is_student_verified(current["profile"])


def _uuid_or_404(product_id: str) -> str:
    """Malformed ids are client errors, never 500s (specs/03 conventions)."""
    try:
        return str(_uuid.UUID(product_id))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail="Product not found")


@router.get("/categories", response_model=list[CategoryOut])
def list_categories() -> list[CategoryOut]:
    rows = (
        get_service_client()
        .table("categories")
        .select("*")
        .order("name")
        .execute()
        .data
    )
    return [CategoryOut(**row) for row in rows]


@router.get("/products", response_model=ProductListResponse, response_model_exclude_none=True)
def list_products_endpoint(
    q: str | None = None,
    category: str | None = None,
    sort: str = "popularity",
    availability: str = "all",
    seller_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current: dict | None = Depends(get_optional_user),
) -> ProductListResponse:
    if sort not in SORTS:
        raise HTTPException(status_code=400, detail=f"Invalid sort: {sort}")
    # FR-16 ruling: sold/zero-stock items never appear in /products regardless
    # of this flag (they remain reachable via /products/{id}), so "in-stock"
    # vs "all" is accepted for API compatibility and behaves identically.
    if availability not in ("all", "in-stock"):
        raise HTTPException(status_code=400, detail=f"Invalid availability: {availability}")

    if seller_id:
        try:
            _uuid.UUID(seller_id)
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid seller_id")
    seller_is_self = bool(current and seller_id and seller_id == current["profile"]["id"])
    items, total = list_products(
        q=q,
        category=category,
        sort=sort,
        seller_id=seller_id,
        seller_is_self=seller_is_self,
        limit=limit,
        offset=offset,
        verified=_verified(current),
    )
    return ProductListResponse(items=items, total=total)


@router.get("/products/{product_id}/similar", response_model=list[ProductOut], response_model_exclude_none=True)
def product_similar(
    product_id: str,
    current: dict | None = Depends(get_optional_user),
) -> list[ProductOut]:
    product_id = _uuid_or_404(product_id)
    row = get_product_row(product_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return similar_products(row, _verified(current))


@router.get("/products/{product_id}", response_model=ProductOut, response_model_exclude_none=True)
def product_detail(
    product_id: str,
    current: dict | None = Depends(get_optional_user),
) -> ProductOut:
    product_id = _uuid_or_404(product_id)
    if current:
        # FR-11 + FR-26: record the view BEFORE fetching so the payload
        # reflects the popularity bump (audited: stale-payload fix).
        record_product_view(product_id, current["profile"]["id"])
    row = get_product_row(product_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductOut(**serialize_product(row, _verified(current)))
