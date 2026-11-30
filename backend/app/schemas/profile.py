"""Profile schemas (specs/03 profile section) — phone is immutable (FR-22)."""

from app.schemas.base import CamelModel


class ProfileUpdateRequest(CamelModel):
    full_name: str | None = None
    college: str | None = None
    # `phone` intentionally absent: the server ignores it (FR-22 ruling)


class CategoryPicksRequest(CamelModel):
    category_slugs: list[str]


class AddressCreateRequest(CamelModel):
    label: str
    full_name: str
    phone: str
    line1: str
    city: str
    state: str
    pincode: str
