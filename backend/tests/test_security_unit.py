"""Unit tests for app.core.security — OTP generation/hashing + verify_token
crypto (FR-1, specs/03 auth table). Pure crypto, no network or DB.

APP_SECRET is read from settings (backend/.env) but is never printed.
"""

import hashlib
import re
import time

import jwt
import pytest

from app.core.config import get_settings
from app.core.security import generate_otp, hash_otp, mint_verify_token, verify_verify_token

PHONE = "9876500011"
JTI = "11111111-2222-3333-4444-555555555555"
OTHER_SECRET = "qa-adversarial-wrong-secret-not-from-env"


def _claims(**overrides) -> dict:
    now = int(time.time())
    payload = {
        "phone": PHONE,
        "purpose": "register",
        "jti": JTI,
        "iat": now,
        "exp": now + 600,
    }
    payload.update(overrides)
    return payload


def _token_without(field: str) -> str:
    payload = _claims()
    payload.pop(field)
    return jwt.encode(payload, get_settings().app_secret, algorithm="HS256")


# ---------------------------------------------------------------- OTP ------


def test_generate_otp_is_six_digits() -> None:
    for _ in range(100):
        code = generate_otp()
        assert isinstance(code, str)
        assert len(code) == 6
        assert code.isdigit()


def test_generate_otp_varies_across_calls() -> None:
    codes = {generate_otp() for _ in range(100)}
    assert len(codes) >= 95  # collisions from a 10^6 space should be rare


def test_hash_otp_is_sha256_hex_of_code() -> None:
    digest = hash_otp("123456")
    assert digest == hashlib.sha256(b"123456").hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_hash_otp_differs_per_code() -> None:
    assert hash_otp("123456") != hash_otp("654321")


# --------------------------------------------------------- verify_token ----


def test_mint_verify_token_roundtrip_claims() -> None:
    token = mint_verify_token(PHONE, JTI)
    claims = verify_verify_token(token)
    assert claims["phone"] == PHONE
    assert claims["purpose"] == "register"
    assert claims["jti"] == JTI


def test_expired_token_raises_expired_signature() -> None:
    expired = _claims(iat=int(time.time()) - 3600, exp=int(time.time()) - 1800)
    token = jwt.encode(expired, get_settings().app_secret, algorithm="HS256")
    with pytest.raises(jwt.ExpiredSignatureError):
        verify_verify_token(token)


def test_token_signed_with_other_secret_raises_invalid_signature() -> None:
    token = jwt.encode(_claims(), OTHER_SECRET, algorithm="HS256")
    with pytest.raises(jwt.InvalidSignatureError):
        verify_verify_token(token)


def test_login_purpose_token_rejected() -> None:
    token = jwt.encode(
        _claims(purpose="login"), get_settings().app_secret, algorithm="HS256"
    )
    with pytest.raises(ValueError):
        verify_verify_token(token)


def test_token_missing_jti_rejected() -> None:
    with pytest.raises(ValueError):
        verify_verify_token(_token_without("jti"))


def test_token_missing_phone_rejected() -> None:
    with pytest.raises(ValueError):
        verify_verify_token(_token_without("phone"))


def test_tampered_payload_rejected() -> None:
    token = mint_verify_token(PHONE, JTI)
    header, payload, signature = token.split(".")
    flipped = ("A" if payload[0] != "A" else "B") + payload[1:]
    tampered = f"{header}.{flipped}.{signature}"
    with pytest.raises(jwt.PyJWTError):
        verify_verify_token(tampered)
