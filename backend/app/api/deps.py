"""Auth dependencies (specs/03): Bearer Supabase access token -> auth user + profile.

Token verification goes through supabase.auth.get_user(token) on a stateless
anon client (works with legacy and asymmetric signing keys, specs/03)."""

import uuid as _uuid

from fastapi import Header, HTTPException

from app.services.profile import get_profile
from app.services.supabase import AuthApiError, create_anon_client


def uuid_or_404(value: str) -> str:
    """Normalize a path id to a uuid string; malformed ids are client errors
    (404 "not found"), never 500s (specs/03 conventions)."""
    try:
        return str(_uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail="Not found")


def _bearer_token(authorization: str | None) -> str:
    """Extracted token, or '' when absent/malformed."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return ""
    parts = authorization.split(None, 1)
    return parts[1].strip() if len(parts) == 2 else ""


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    """Returns {"token": access_token, "profile": profile_row}. 401 otherwise."""
    token = _bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")

    try:
        user = create_anon_client().auth.get_user(token).user
    except AuthApiError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    profile = get_profile(user.id)
    if profile is None:
        raise HTTPException(status_code=401, detail="Profile not found")
    return {"token": token, "profile": profile}


def get_optional_user(authorization: str | None = Header(default=None)) -> dict | None:
    """Optional-auth variant (specs/03 conventions): an invalid or expired
    token is treated as anonymous — no 401 — on catalog/feed endpoints."""
    token = _bearer_token(authorization)
    if not token:
        return None
    try:
        user = create_anon_client().auth.get_user(token).user
    except AuthApiError:
        return None
    if user is None:
        return None
    profile = get_profile(user.id)
    if profile is None:
        return None
    return {"token": token, "profile": profile}
