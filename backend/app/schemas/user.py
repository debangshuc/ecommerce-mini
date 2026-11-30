"""User-facing schemas (match frontend/src/types/user.ts + isStudentVerified, specs/03)."""

from pydantic import Field

from app.schemas.base import CamelModel


class AddressOut(CamelModel):
    id: str
    label: str
    full_name: str
    phone: str
    line1: str
    city: str
    state: str
    pincode: str
    is_default: bool = Field(default=False)


class UserOut(CamelModel):
    id: str
    full_name: str
    email: str
    phone: str
    college: str = ""
    addresses: list[AddressOut] = Field(default_factory=list)
    is_student_verified: bool = False
