"""OTP + verify_token crypto (FR-1, specs/03 auth table).

- 6-digit OTP, 10-minute validity, single use, max 5 verify attempts.
- verify_token: HS256 JWT signed with APP_SECRET, claims
  {phone, purpose: "register", jti: otp_codes.row_id}, 10-minute expiry.
  Single use at register time is enforced via otp_codes.used_for_register (T2b).
"""

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import get_settings

OTP_LENGTH = 6
OTP_TTL_MINUTES = 10
MAX_OTP_ATTEMPTS = 5
TOKEN_PURPOSE = "register"
TOKEN_ALGORITHM = "HS256"


def generate_otp() -> str:
    return f"{secrets.randbelow(10 ** OTP_LENGTH):0{OTP_LENGTH}d}"


def hash_otp(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def validate_password(password: str) -> None:
    """FR-6 (matches the existing signup UI rules): >=8 chars, >=1 uppercase, >=1 digit."""
    if (
        len(password or "") < 8
        or not re.search(r"[A-Z]", password)
        or not re.search(r"[0-9]", password)
    ):
        raise ValueError("Password must be at least 8 characters with one uppercase letter and one digit")


def mint_verify_token(phone: str, jti: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "phone": phone,
        "purpose": TOKEN_PURPOSE,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=OTP_TTL_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, get_settings().app_secret, algorithm=TOKEN_ALGORITHM)


def verify_verify_token(token: str) -> dict:
    """Returns the claims; raises on invalid/expired/wrong-signature tokens
    (jwt.PyJWTError) or on a wrong-purpose/malformed token (ValueError)."""
    claims = jwt.decode(token, get_settings().app_secret, algorithms=[TOKEN_ALGORITHM])
    if claims.get("purpose") != TOKEN_PURPOSE:
        raise ValueError("wrong token purpose")
    if not claims.get("phone") or not claims.get("jti"):
        raise ValueError("malformed token claims")
    return claims
