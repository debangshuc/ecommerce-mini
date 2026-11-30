"""Adversarial API tests for /api/health + the OTP flow (T2a, FR-1).

Runs in-process via TestClient against the real Supabase DB (intended).
The service-role client is used for DB assertions/cleanup only. Every
otp_codes row created by a test is deleted in teardown (conftest
``used_phones``), so re-runs stay green.

Error-message discipline: assertion messages never dump response bodies of
successful token endpoints (they contain signed JWTs); no secret from .env
is ever printed.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import get_settings
from app.core.security import hash_otp, verify_verify_token

HEALTH = "/api/health"
SEND = "/api/auth/otp/send"
VERIFY = "/api/auth/otp/verify"
REGISTERED_PHONE = "9876543210"  # seed.py demo user Aarav Sharma


def _wrong_code_for(dev_otp: str) -> str:
    """A 6-digit code guaranteed to differ from the real one."""
    return "000000" if dev_otp != "000000" else "999999"


def _request_otp(client, phone: str) -> str:
    resp = client.post(SEND, json={"phone": phone})
    assert resp.status_code == 200, f"otp/send failed with {resp.status_code}"
    body = resp.json()
    assert "devOtp" in body, "MOCK_OTP=true must surface devOtp"
    return body["devOtp"]


def _newest_otp_row(service, phone: str) -> dict:
    rows = (
        service.table("otp_codes")
        .select("id,phone,code_hash,expires_at,consumed,attempts,used_for_register")
        .eq("phone", phone)
        .order("expires_at", desc=True)
        .limit(1)
        .execute()
        .data
    )
    assert rows, f"expected an otp_codes row for the test phone"
    return rows[0]


# ---------------------------------------------------------------- health ---


def test_health_returns_ok(client) -> None:
    resp = client.get(HEALTH)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ------------------------------------------------------------- otp/send ----


def test_send_fresh_phone_returns_exact_camelcase_body(client, fresh_phone) -> None:
    phone = fresh_phone()
    resp = client.post(SEND, json={"phone": phone})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"ok", "devOtp"}
    assert "dev_otp" not in body  # snake_case must never leak
    assert body["ok"] is True
    dev = body["devOtp"]
    assert isinstance(dev, str)
    assert len(dev) == 6 and dev.isdigit()


def test_send_registered_phone_conflicts_409(client) -> None:
    resp = client.post(SEND, json={"phone": REGISTERED_PHONE})
    assert resp.status_code == 409
    assert "detail" in resp.json()


def test_send_invalid_phone_rejected_400(client) -> None:
    resp = client.post(SEND, json={"phone": "12345"})
    assert resp.status_code == 400
    assert "detail" in resp.json()


def test_send_missing_phone_field_422(client) -> None:
    resp = client.post(SEND, json={})
    assert resp.status_code == 422
    assert "detail" in resp.json()


def test_send_normalizes_formatted_phone(client, fresh_phone, service) -> None:
    """specs/02: +91/91 prefixes, spaces and dashes are stripped before every
    lookup — sending a formatted variant must land on the bare digits."""
    phone = fresh_phone()
    resp = client.post(SEND, json={"phone": f"+91-{phone[:5]}-{phone[5:]}"})
    assert resp.status_code == 200
    row = _newest_otp_row(service, phone)
    assert row["phone"] == phone


# ------------------------------------------------------- verify attempts ---


def test_wrong_code_increments_attempts_1_2_3(client, fresh_phone, service) -> None:
    phone = fresh_phone()
    dev = _request_otp(client, phone)
    wrong = _wrong_code_for(dev)
    for expected_attempts in (1, 2, 3):
        resp = client.post(VERIFY, json={"phone": phone, "code": wrong})
        assert resp.status_code == 400
        assert "detail" in resp.json()
        row = _newest_otp_row(service, phone)
        assert row["attempts"] == expected_attempts
        assert row["consumed"] is False


def test_lockout_after_five_wrong_attempts(client, fresh_phone, service) -> None:
    """FR-1: max 5 verify attempts — even the correct code is dead after."""
    phone = fresh_phone()
    dev = _request_otp(client, phone)
    wrong = _wrong_code_for(dev)
    statuses = [
        client.post(VERIFY, json={"phone": phone, "code": wrong}).status_code
        for _ in range(5)
    ]
    assert statuses == [400, 400, 400, 400, 400]

    resp = client.post(VERIFY, json={"phone": phone, "code": dev})
    assert resp.status_code == 400, "correct code must be rejected once locked"
    row = _newest_otp_row(service, phone)
    assert row["attempts"] == 5
    assert row["consumed"] is True


# ------------------------------------------------------------- happy path --


def test_verify_correct_code_happy_path(client, fresh_phone, service) -> None:
    phone = fresh_phone()
    dev = _request_otp(client, phone)

    resp = client.post(VERIFY, json={"phone": phone, "code": dev})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"verifyToken"}
    assert "verify_token" not in body  # snake_case must never leak

    claims = verify_verify_token(body["verifyToken"])
    assert claims["phone"] == phone
    assert claims["purpose"] == "register"

    row = _newest_otp_row(service, phone)
    assert row["consumed"] is True
    assert row["used_for_register"] is False
    assert claims["jti"] == row["id"]


def test_correct_code_is_single_use(client, fresh_phone) -> None:
    phone = fresh_phone()
    dev = _request_otp(client, phone)

    first = client.post(VERIFY, json={"phone": phone, "code": dev})
    assert first.status_code == 200
    second = client.post(VERIFY, json={"phone": phone, "code": dev})
    assert second.status_code == 400
    assert "detail" in second.json()


# ----------------------------------------------------- direct DB inserts ---


def test_expired_otp_rejected_400(client, fresh_phone, service) -> None:
    phone = fresh_phone()
    code = "135790"
    expired_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    service.table("otp_codes").insert(
        {"phone": phone, "code_hash": hash_otp(code), "expires_at": expired_at.isoformat()}
    ).execute()

    resp = client.post(VERIFY, json={"phone": phone, "code": code})
    assert resp.status_code == 400
    assert "detail" in resp.json()


def test_already_consumed_otp_rejected_400(client, fresh_phone, service) -> None:
    phone = fresh_phone()
    code = "246813"
    future = datetime.now(timezone.utc) + timedelta(minutes=10)
    service.table("otp_codes").insert(
        {
            "phone": phone,
            "code_hash": hash_otp(code),
            "expires_at": future.isoformat(),
            "consumed": True,
        }
    ).execute()

    resp = client.post(VERIFY, json={"phone": phone, "code": code})
    assert resp.status_code == 400
    assert "detail" in resp.json()


def test_verify_without_otp_requested_400_not_500(client, fresh_phone) -> None:
    phone = fresh_phone()  # never sent an OTP, no rows exist
    resp = client.post(VERIFY, json={"phone": phone, "code": "909090"})
    assert resp.status_code == 400
    assert "detail" in resp.json()


# ----------------------------------------------------------- conventions ---


def test_error_envelope_uses_detail_shape(client) -> None:
    """specs/03 conventions: errors are FastAPI {"detail": ...} bodies."""
    responses = [
        client.post(SEND, json={"phone": "12345"}),  # 400 invalid phone
        client.post(SEND, json={}),  # 422 missing field
        client.post(SEND, json={"phone": REGISTERED_PHONE}),  # 409 registered
    ]
    for resp in responses:
        assert resp.status_code >= 400
        assert "detail" in resp.json()


@pytest.mark.xfail(
    reason="Production spec deviation (specs/03 auth table: 'devOtp present only "
    "when MOCK_OTP=true'): with MOCK_OTP=false the body still contains the key as "
    "'devOtp': null. OtpSendResponse (app/schemas/auth.py) has no exclude_none and "
    "app/api/auth.py:otp_send doesn't set response_model_exclude_none. Severity: "
    "low (frontend treats null as absent). Do NOT 'fix' from the test side.",
    strict=False,
)
def test_send_omits_devotp_when_mock_otp_disabled(client, fresh_phone) -> None:
    """specs/03 auth table: devOtp present ONLY when MOCK_OTP=true."""
    monkeypatch_target = get_settings()
    original = monkeypatch_target.mock_otp
    monkeypatch_target.mock_otp = False
    try:
        phone = fresh_phone()
        resp = client.post(SEND, json={"phone": phone})
        assert resp.status_code == 200
        body = resp.json()
        assert "devOtp" not in body, (
            "spec: devOtp must be absent from the body when MOCK_OTP=false"
        )
    finally:
        monkeypatch_target.mock_otp = original
