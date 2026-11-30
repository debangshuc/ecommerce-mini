"""Order schemas (specs/03 orders section) — frontend Order shape + discountAmount."""

from pydantic import Field

from app.schemas.base import CamelModel


class OrderItemCreate(CamelModel):
    product_id: str
    quantity: int


class InlineAddress(CamelModel):
    full_name: str
    phone: str
    line1: str
    city: str
    state: str
    pincode: str


class OrderCreateRequest(CamelModel):
    items: list[OrderItemCreate]
    address_id: str | None = None
    address: InlineAddress | None = None
    payment_method: str


class OrderItemOut(CamelModel):
    product_id: str | None = None
    name: str
    image: str
    price: float
    quantity: int


class OrderOut(CamelModel):
    id: str
    date: str
    status: str
    items: list[OrderItemOut]
    subtotal: float
    discount_amount: float = 0
    delivery_charge: float
    total: float
    payment_method: str
    shipping_address: str
