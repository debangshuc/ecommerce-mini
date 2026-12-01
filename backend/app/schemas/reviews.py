"""Review schemas (specs/03 reviews section; FR-20/FR-21)."""

from datetime import datetime

from pydantic import Field, StrictInt

from app.schemas.base import CamelModel


class ReviewOut(CamelModel):
    id: str
    user_name: str
    rating: int
    comment: str | None = None
    created_at: datetime


class ReviewListResponse(CamelModel):
    items: list[ReviewOut] = Field(default_factory=list)


class ReviewCreateRequest(CamelModel):
    """StrictInt: no "4"/4.5/bool coercion — malformed types are client
    errors at the boundary; the 1–5 range stays a service-level 400."""

    rating: StrictInt
    comment: str | None = None
