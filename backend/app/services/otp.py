"""OTP lifecycle against otp_codes (FR-1, specs/02): create, verify, single-use.

Deep module, small interface:
  send_otp(phone)   -> (code, otp_row_id)   [cleans expired rows for the phone first]
  verify_otp(phone, code) -> otp_row_id (the verify_token jti)
Errors: OtpInvalid (wrong/expired/consumed/locked), OtpTooManyAttempts.
"""

from datetime import datetime, timedelta, timezone

from postgrest.exceptions import APIError

from app.core.security import MAX_OTP_ATTEMPTS, OTP_TTL_MINUTES, generate_otp, hash_otp
from app.services.supabase import get_service_client


class OtpError(Exception):
    pass


class OtpInvalid(OtpError):
    pass


class OtpTooManyAttempts(OtpError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def send_otp(phone: str) -> tuple[str, str]:
    """Create a fresh OTP row. Returns (plain_code, row_id)."""
    sb = get_service_client()
    # Cleanup of expired rows on each send (specs/02).
    sb.table("otp_codes").delete().eq("phone", phone).lt(
        "expires_at", _utc_now().isoformat()
    ).execute()

    code = generate_otp()
    try:
        row = (
            sb.table("otp_codes")
            .insert({
                "phone": phone,
                "code_hash": hash_otp(code),
                "expires_at": (_utc_now() + timedelta(minutes=OTP_TTL_MINUTES)).isoformat(),
            })
            .execute()
            .data[0]
        )
    except APIError as exc:
        raise OtpError(f"could not store OTP: {exc}") from exc
    return code, row["id"]


def verify_otp(phone: str, code: str) -> str:
    """Validate the newest OTP for the phone. On success marks it consumed and
    returns the row id (used as the verify_token jti)."""
    sb = get_service_client()
    rows = (
        sb.table("otp_codes")
        .select("id,code_hash,expires_at,consumed,attempts")
        .eq("phone", phone)
        .order("expires_at", desc=True)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise OtpInvalid("no OTP requested for this phone")

    row = rows[0]
    if row["consumed"] or row["attempts"] >= MAX_OTP_ATTEMPTS:
        raise OtpInvalid("code already used or locked")
    if _parse(row["expires_at"]) <= _utc_now():
        raise OtpInvalid("code expired")
    if hash_otp(code) != row["code_hash"]:
        attempts = row["attempts"] + 1
        dead = attempts >= MAX_OTP_ATTEMPTS
        sb.table("otp_codes").update(
            {"attempts": attempts, "consumed": dead}
        ).eq("id", row["id"]).execute()
        if dead:
            raise OtpTooManyAttempts("too many attempts")
        raise OtpInvalid("invalid code")

    sb.table("otp_codes").update({"consumed": True}).eq("id", row["id"]).execute()
    return row["id"]


def claim_register_jti(jti: str, phone: str) -> None:
    """Register-time single use (specs/02): reject tokens whose otp row is
    already used or belongs to a different phone, otherwise mark it used.
    Call only after the token's JWT signature/expiry/purpose checks pass."""
    sb = get_service_client()
    rows = (
        sb.table("otp_codes")
        .select("id,phone,used_for_register")
        .eq("id", jti)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        raise OtpInvalid("verification token is no longer valid")
    if rows[0]["used_for_register"]:
        raise OtpInvalid("verification token already used")
    if rows[0]["phone"] != phone:
        # Anti-forgery binding for unused rows: the jti must belong to the
        # phone the token claims (audited: specs/06-style defense).
        raise OtpInvalid("verification token does not match this phone")
    sb.table("otp_codes").update({"used_for_register": True}).eq("id", jti).execute()
