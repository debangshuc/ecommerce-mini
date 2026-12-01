"""Catalog schemas (specs/03 — frontend types are the contract)."""

from pydantic import Field

from app.schemas.base import CamelModel


class CategoryOut(CamelModel):
    id: str
    name: str
    slug: str
    description: str
    image: str
    accent: str


class ProductOut(CamelModel):
    id: str
    name: str
    description: str
    price: float
    category: str
    image: str
    images: list[str] = Field(default_factory=list)
    stock: int
    rating: float = 0
    review_count: int = 0
    popularity: int = 0
    brand: str | None = None
    tags: list[str] | None = None
    discounted_price: float | None = None
    is_sold: bool = False


class ProductListResponse(CamelModel):
    items: list[ProductOut]
    total: int
