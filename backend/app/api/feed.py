"""Feed router — personalized product feed (FR-10, FR-26; specs/03)."""

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_optional_user
from app.schemas.catalog import ProductOut
from app.services.feed import personalized_feed
from app.services.profile import is_student_verified

router = APIRouter(prefix="/feed", tags=["feed"])


@router.get("/products", response_model=list[ProductOut], response_model_exclude_none=True)
def feed(
    limit: int = Query(24, ge=1, le=100),
    current: dict | None = Depends(get_optional_user),
) -> list[ProductOut]:
    verified = bool(current) and is_student_verified(current["profile"])
    return personalized_feed(current["profile"] if current else None, verified, limit)
