"""Profile module: user payload serialization + student-verified logic (FR-7).

Small interface:
  get_profile(auth_id)                  -> profile row dict | None
  get_user_payload(profile)             -> frontend `User` shape (+ isStudentVerified)
  is_student_verified(profile)          -> bool (recomputed server-side, never trusted)
  stamp_student_confirmation(profile)   -> bool (True when it stamped; login/me time, specs/02)
  find_auth_user_by_email(email)        -> auth user | None
  update_profile(profile, name, college) -> profile (FR-22: phone never written)
  set_category_picks(profile, slugs)     -> stored picks (FR-23; ValueError on invalid)
  list_addresses(user_id)                -> address rows
  add_address(user_id, data)             -> created row (first becomes default)
  delete_address(user_id, address_id)    -> bool (default reassigned)
  set_default_address(user_id, addr_id)  -> updated row | None
"""

import uuid as _uuid

from datetime import datetime, timezone

from app.core.config import get_settings
from app.services.supabase import get_service_client


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_allowlisted_email(email: str) -> bool:
    """Student-domain allowlist match (specs/00 decision 5)."""
    domain = (email or "").rsplit("@", 1)[-1].lower()
    return any(
        domain == entry.lstrip(".") or domain.endswith(entry if entry.startswith(".") else f".{entry}")
        for entry in get_settings().student_email_domain_list
    )


def get_profile(auth_id: str) -> dict | None:
    rows = (
        get_service_client()
        .table("profiles")
        .select("*")
        .eq("id", auth_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def is_student_verified(profile: dict) -> bool:
    """Verified = student-allowlisted email AND confirmed (specs/00 decision 5).
    The stamp below is only ever set by the backend for allowlisted domains."""
    return bool(profile.get("student_email_confirmed_at")) and is_allowlisted_email(
        profile.get("email", "")
    )


def stamp_student_confirmation(profile: dict) -> bool:
    """When the auth email is newly confirmed and allowlisted, record it (specs/02:
    observed at login/me time). Returns True when the row was updated."""
    if profile.get("student_email_confirmed_at") or not is_allowlisted_email(profile.get("email", "")):
        return False
    stamp = _now_iso()
    (
        get_service_client()
        .table("profiles")
        .update({"student_email_confirmed_at": stamp})
        .eq("id", profile["id"])
        .execute()
    )
    profile["student_email_confirmed_at"] = stamp
    return True


def get_user_payload(profile: dict) -> dict:
    """Frontend `User` shape (camelCase) + isStudentVerified."""
    addresses = (
        get_service_client()
        .table("addresses")
        .select("*")
        .eq("user_id", profile["id"])
        .execute()
        .data
    )
    return {
        "id": profile["id"],
        "fullName": profile["full_name"],
        "email": profile["email"],
        "phone": profile["phone"],
        "college": profile.get("college") or "",
        "addresses": [
            {
                "id": a["id"],
                "label": a["label"],
                "fullName": a["full_name"],
                "phone": a["phone"],
                "line1": a["line1"],
                "city": a["city"],
                "state": a["state"],
                "pincode": a["pincode"],
                "isDefault": a["is_default"],
            }
            for a in addresses
        ],
        "isStudentVerified": is_student_verified(profile),
    }


def find_auth_user_by_email(email: str):
    """Admin lookup by email (service key — admin API is service-only)."""
    sb = get_service_client()
    page = 1
    while True:
        resp = sb.auth.admin.list_users(page=page, per_page=200)
        batch = getattr(resp, "users", resp) or []
        for user in batch:
            if (user.email if hasattr(user, "email") else user.get("email", "")).lower() == email:
                return user
        if len(batch) < 200:
            return None
        page += 1


# --- Mutations (T3b) --------------------------------------------------------

def update_profile(profile: dict, full_name: str | None, college: str | None) -> dict:
    """FR-22: name/college only — the server ignores `phone` if a caller sends it."""
    updates: dict = {}
    if full_name is not None:
        name = full_name.strip()
        if not name:
            raise ValueError("Name cannot be empty")
        updates["full_name"] = name
    if college is not None:
        updates["college"] = college.strip()
    if updates:
        (
            get_service_client()
            .table("profiles")
            .update(updates)
            .eq("id", profile["id"])
            .execute()
        )
        profile.update(updates)
    return profile


def set_category_picks(profile: dict, slugs: list[str]) -> list[str]:
    """FR-23: re-pick feed categories. Returns the stored picks; raises ValueError
    when fewer than one valid slug is supplied."""
    picks = list(dict.fromkeys(s.strip() for s in slugs if s.strip()))
    if not picks:
        raise ValueError("Pick at least one category")
    found = {
        row["slug"]
        for row in get_service_client()
        .table("categories")
        .select("slug")
        .in_("slug", picks)
        .execute()
        .data
    }
    unknown = [s for s in picks if s not in found]
    if unknown:
        raise ValueError(f"Unknown categories: {', '.join(unknown)}")
    (
        get_service_client()
        .table("profiles")
        .update({"category_picks": picks})
        .eq("id", profile["id"])
        .execute()
    )
    profile["category_picks"] = picks
    return picks


def list_addresses(user_id: str) -> list[dict]:
    return (
        get_service_client()
        .table("addresses")
        .select("*")
        .eq("user_id", user_id)
        .order("id")
        .execute()
        .data
    )


def _address_or_none(user_id: str, address_id: str) -> dict | None:
    # Malformed (non-uuid) ids are client errors → treated as "not found"
    # so the router returns 404, never a 500 (specs/03 conventions).
    try:
        _uuid.UUID(address_id)
    except (ValueError, AttributeError, TypeError):
        return None
    rows = (
        get_service_client()
        .table("addresses")
        .select("*")
        .eq("user_id", user_id)
        .eq("id", address_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def add_address(user_id: str, data: dict) -> dict:
    """Create an address; the user's first address becomes the default (specs/03)."""
    existing = list_addresses(user_id)
    row = {
        "user_id": user_id,
        "label": data["label"].strip(),
        "full_name": data["full_name"].strip(),
        "phone": data["phone"].strip(),
        "line1": data["line1"].strip(),
        "city": data["city"].strip(),
        "state": data["state"].strip(),
        "pincode": data["pincode"].strip(),
        "is_default": not existing,  # first address becomes default
    }
    for field, value in row.items():
        if field != "is_default" and not value:
            raise ValueError(f"{field.replace('_', ' ')} cannot be empty")
    return (
        get_service_client()
        .table("addresses")
        .insert(row)
        .execute()
        .data[0]
    )


def delete_address(user_id: str, address_id: str) -> bool:
    """Hard delete scoped to the owner; the default is reassigned to the first
    remaining address (specs/03). Returns False when the id isn't the owner's."""
    address = _address_or_none(user_id, address_id)
    if address is None:
        return False
    (
        get_service_client()
        .table("addresses")
        .delete()
        .eq("user_id", user_id)  # defense-in-depth alongside the ownership check
        .eq("id", address_id)
        .execute()
    )
    if address["is_default"]:
        remaining = list_addresses(user_id)
        if remaining:
            (
                get_service_client()
                .table("addresses")
                .update({"is_default": True})
                .eq("id", remaining[0]["id"])
                .execute()
            )
    return True


def set_default_address(user_id: str, address_id: str) -> dict | None:
    """Make the address the only default; returns the updated row."""
    address = _address_or_none(user_id, address_id)
    if address is None:
        return None
    sb = get_service_client()
    for other in list_addresses(user_id):
        if other["id"] != address_id and other["is_default"]:
            sb.table("addresses").update({"is_default": False}).eq("id", other["id"]).execute()
    return (
        sb.table("addresses")
        .update({"is_default": True})
        .eq("id", address_id)
        .execute()
        .data[0]
    )
