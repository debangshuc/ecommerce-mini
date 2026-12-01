"""Reviews router — GET public, POST buyer-only (specs/03; FR-20/FR-21).

GET needs no auth dependency at all: reviews are public data, and the specs'
optional-auth convention (invalid token -> anonymous) is trivially satisfied
when the token is simply never inspected."""

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError

from app.api.deps import get_current_user, uuid_or_404
from app.schemas.reviews import ReviewCreateRequest, ReviewListResponse, ReviewOut
from app.services.reviews import ReviewError, create_review, list_reviews

router = APIRouter(tags=["reviews"])


@router.get("/products/{product_id}/reviews", response_model=ReviewListResponse)
def get_reviews(product_id: str) -> ReviewListResponse:
    product_id = uuid_or_404(product_id)
    try:
        items = list_reviews(product_id)
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return ReviewListResponse(items=[ReviewOut(**item) for item in items])


@router.post("/products/{product_id}/reviews", response_model=ReviewOut)
def post_review(
    product_id: str,
    body: ReviewCreateRequest,
    current: dict = Depends(get_current_user),
) -> ReviewOut:
    product_id = uuid_or_404(product_id)
    try:
        item = create_review(
            user_id=current["profile"]["id"],
            full_name=current["profile"]["full_name"],
            product_id=product_id,
            rating=body.rating,
            comment=body.comment,
        )
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except APIError:
        raise HTTPException(
            status_code=503, detail="Could not save the review — try again"
        )
    return ReviewOut(**item)
