"""Auth request/response schemas (specs/03 auth table)."""

from pydantic import Field

from app.schemas.base import CamelModel
from app.schemas.user import UserOut


class OtpSendRequest(CamelModel):
    phone: str


class OtpSendResponse(CamelModel):
    ok: bool = True
    dev_otp: str | None = Field(default=None, description="Present only when MOCK_OTP=true")


class OtpVerifyRequest(CamelModel):
    phone: str
    code: str


class OtpVerifyResponse(CamelModel):
    verify_token: str


class RegisterRequest(CamelModel):
    full_name: str
    email: str
    password: str
    phone: str
    verify_token: str
    category_slugs: list[str]
    college: str | None = None


class RegisterResponse(CamelModel):
    message: str


class LoginRequest(CamelModel):
    email: str
    password: str


class LoginResponse(CamelModel):
    access_token: str
    refresh_token: str
    user: UserOut


class RefreshRequest(CamelModel):
    refresh_token: str


class RefreshResponse(CamelModel):
    access_token: str
    refresh_token: str


class ResendRequest(CamelModel):
    email: str


class MessageResponse(CamelModel):
    ok: bool = True
