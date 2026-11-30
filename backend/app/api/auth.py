"""Auth router — thin: normalize/validate, delegate to services, map errors to HTTP (specs/03)."""

import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.phone import normalize_phone
from app.core.security import mint_verify_token, validate_password, verify_verify_token
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MessageResponse,
    OtpSendRequest,
    OtpSendResponse,
    OtpVerifyRequest,
    OtpVerifyResponse,
    RefreshRequest,
    RefreshResponse,
    RegisterRequest,
    RegisterResponse,
    ResendRequest,
)
from app.schemas.user import UserOut
from app.services.otp import OtpError, OtpInvalid, OtpTooManyAttempts, claim_register_jti, send_otp, verify_otp
from app.services.profile import (
    find_auth_user_by_email,
    get_profile,
    get_user_payload,
    is_allowlisted_email,
    stamp_student_confirmation,
)
from app.services.sms import get_sms_provider
from app.services.supabase import AuthApiError, create_anon_client, get_service_client, revoke_session

router = APIRouter(prefix="/auth", tags=["auth"])

# In-memory per-instance state (demo-grade, specs/06 #3: nothing more).
_RESEND_COOLDOWN = timedelta(seconds=60)
_resend_log: dict[str, datetime] = {}

_VALID_EMAIL = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


def _u(obj, name):
    """Attribute-or-key accessor — auth SDK shapes vary across versions."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_or_400(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit Indian mobile number")


# --- OTP (T2a) --------------------------------------------------------------

@router.post("/otp/send", response_model=OtpSendResponse, response_model_exclude_none=True)
def otp_send(body: OtpSendRequest) -> OtpSendResponse:
    phone = _normalize_or_400(body.phone)

    # Ruled (specs/06 spec issue #6): 409 when the phone is already registered.
    existing = (
        get_service_client()
        .table("profiles")
        .select("id")
        .eq("phone", phone)
        .limit(1)
        .execute()
    )
    if existing.data:
        raise HTTPException(status_code=409, detail="Phone already registered")

    try:
        code, _jti = send_otp(phone)
    except OtpError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    get_sms_provider().send_otp(phone, code)
    dev_otp = code if get_settings().mock_otp else None
    return OtpSendResponse(ok=True, dev_otp=dev_otp)


@router.post("/otp/verify", response_model=OtpVerifyResponse)
def otp_verify(body: OtpVerifyRequest) -> OtpVerifyResponse:
    phone = _normalize_or_400(body.phone)
    try:
        jti = verify_otp(phone, body.code.strip())
    except OtpTooManyAttempts as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OtpInvalid as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OtpError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return OtpVerifyResponse(verify_token=mint_verify_token(phone, jti))


# --- Register (T2b) ---------------------------------------------------------

@router.post("/register", response_model=RegisterResponse)
def register(body: RegisterRequest) -> RegisterResponse:
    email = body.email.strip().lower()
    if not _VALID_EMAIL.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    phone = _normalize_or_400(body.phone)
    try:
        validate_password(body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # verify_token contract (specs/03): signature, expiry, purpose, phone match.
    try:
        claims = verify_verify_token(body.verify_token)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid or expired verification token")
    if claims.get("phone") != phone:
        raise HTTPException(status_code=400, detail="Verification token does not match this phone")

    # Category picks (FR-3): >=1, all must be seeded slugs.
    slugs = list(dict.fromkeys(s.strip() for s in (body.category_slugs or []) if s.strip()))
    if not slugs:
        raise HTTPException(status_code=400, detail="Pick at least one category")
    found = {
        row["slug"]
        for row in get_service_client()
        .table("categories")
        .select("slug")
        .in_("slug", slugs)
        .execute()
        .data
    }
    unknown = [s for s in slugs if s not in found]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown categories: {', '.join(unknown)}")

    sb = get_service_client()
    # Duplicate check BEFORE creating the auth user (specs/02).
    duplicates = (
        sb.table("profiles")
        .select("id")
        .or_(f'email.eq."{email}",phone.eq."{phone}"')
        .limit(1)
        .execute()
    )
    if duplicates.data:
        raise HTTPException(status_code=400, detail="Email or phone already registered")

    # Single use: claim the OTP row for registration, bound to the verified
    # phone (specs/02).
    try:
        claim_register_jti(claims["jti"], phone)
    except OtpInvalid as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Create the auth user. DEMO_AUTO_CONFIRM=true -> admin API, email_confirm
    # (no email sent). Otherwise sign_up via the anon key so Supabase sends the
    # confirmation email with email_redirect_to (specs/02).
    settings = get_settings()
    allowlisted = is_allowlisted_email(email)
    try:
        if settings.demo_auto_confirm:
            res = sb.auth.admin.create_user({
                "email": email,
                "password": body.password,
                "email_confirm": True,
                "user_metadata": {"full_name": body.full_name},
            })
            auth_user = _u(res, "user") or res
        else:
            res = create_anon_client().auth.sign_up({
                "email": email,
                "password": body.password,
                "options": {
                    "email_redirect_to": f"{settings.frontend_url}/auth/confirmed",
                    "data": {"full_name": body.full_name},
                },
            })
            auth_user = _u(res, "user")
        auth_id = _u(auth_user, "id")
    except AuthApiError as exc:
        message = (getattr(exc, "message", None) or str(exc))
        if "already" in message.lower() and "registered" in message.lower():
            raise HTTPException(status_code=400, detail="Email already registered")
        raise HTTPException(status_code=400, detail=f"Registration failed: {message}")

    if not auth_id:
        raise HTTPException(status_code=500, detail="Registration failed — please try again")

    # Profile insert; on failure delete the auth user (compensating action, specs/02).
    confirmed = bool(_u(auth_user, "email_confirmed_at"))
    try:
        sb.table("profiles").insert({
            "id": auth_id,
            "full_name": body.full_name.strip(),
            "email": email,
            "phone": phone,
            "college": (body.college or "").strip() or None,
            "category_picks": slugs,
            "student_email_confirmed_at": _now_iso() if (confirmed and allowlisted) else None,
        }).execute()
    except APIError:
        try:
            sb.auth.admin.delete_user(auth_id)
        except AuthApiError:
            pass
        raise HTTPException(status_code=500, detail="Registration failed — please try again")

    if confirmed:
        return RegisterResponse(message="Account created. You can log in now.")
    return RegisterResponse(message="Account created. Confirm your email before logging in.")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- Session (T2b) ----------------------------------------------------------

@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest) -> LoginResponse:
    email = body.email.strip().lower()
    try:
        res = create_anon_client().auth.sign_in_with_password({
            "email": email,
            "password": body.password,
        })
    except AuthApiError as exc:
        message = (getattr(exc, "message", None) or str(exc)).lower()
        if "not confirmed" in message or "confirm" in message:
            raise HTTPException(status_code=400, detail="Confirm your email before logging in")
        raise HTTPException(status_code=400, detail="Invalid email or password")

    session = _u(res, "session")
    user = _u(res, "user")
    if not session or not user:
        raise HTTPException(status_code=400, detail="Invalid email or password")

    profile = get_profile(user.id)
    if profile is None:
        raise HTTPException(status_code=400, detail="Profile not found")
    stamp_student_confirmation(profile)
    return LoginResponse(
        access_token=session.access_token,
        refresh_token=session.refresh_token,
        user=UserOut(**get_user_payload(profile)),
    )


@router.post("/refresh", response_model=RefreshResponse)
def refresh(body: RefreshRequest) -> RefreshResponse:
    try:
        res = create_anon_client().auth.refresh_session(body.refresh_token)
    except AuthApiError:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    session = _u(res, "session")
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return RefreshResponse(access_token=session.access_token, refresh_token=session.refresh_token)


@router.post("/resend-confirmation", response_model=MessageResponse)
def resend_confirmation(body: ResendRequest) -> MessageResponse:
    """FR-24: re-send the signup confirmation email. Always ok:true (never leak
    whether the account exists); ~60s per-email in-memory cooldown (specs/06 #3)."""
    email = body.email.strip().lower()
    now = datetime.now(timezone.utc)
    last = _resend_log.get(email)
    if last and now - last < _RESEND_COOLDOWN:
        raise HTTPException(status_code=429, detail="Confirmation email already sent recently — try again in a minute")
    _resend_log[email] = now
    try:
        user = find_auth_user_by_email(email)
        if user is not None and not _u(user, "email_confirmed_at"):
            create_anon_client().auth.resend({"type": "signup", "email": email})
    except AuthApiError:
        pass
    return MessageResponse()


@router.get("/me", response_model=UserOut)
def me(current: dict = Depends(get_current_user)) -> UserOut:
    stamp_student_confirmation(current["profile"])  # specs/02: checked at login/me time
    return UserOut(**get_user_payload(current["profile"]))


@router.post("/logout", response_model=MessageResponse)
def logout(current: dict = Depends(get_current_user)) -> MessageResponse:
    revoke_session(current["token"])  # best-effort; client clears storage regardless (specs/03)
    return MessageResponse()
