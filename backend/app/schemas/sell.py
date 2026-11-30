"""Sell schemas (specs/03 sell section; validation limits per FR-14)."""

from app.schemas.base import CamelModel
from app.schemas.catalog import ProductOut


class ProductCreateRequest(CamelModel):
    name: str
    description: str = ""
    category_slug: str
    price: float
    stock: int
    image: str = ""
    images: list[str] | None = None
    brand: str | None = None
    tags: list[str] | None = None


class ProductUpdateRequest(CamelModel):
    name: str | None = None
    description: str | None = None
    price: float | None = None
    stock: int | None = None
    is_sold: bool | None = None
    image: str | None = None
    images: list[str] | None = None
    brand: str | None = None
    tags: list[str] | None = None


class ListingOut(ProductOut):
    view_count: int = 0


class UploadResponse(CamelModel):
    url: str
