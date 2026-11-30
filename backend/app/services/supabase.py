"""Supabase clients (specs ground rules).

- get_service_client(): cached service-role client, bypasses RLS.
  NEVER call Supabase auth methods on it.
- create_anon_client(): fresh, stateless anon client per call for GoTrue
  auth flows (sign_up, sign_in). Holds no session.
"""

from functools import lru_cache

import httpx
from supabase import Client, create_client

try:  # supabase-py >= 2.9 renamed the package
    from supabase_auth.errors import AuthApiError
except ImportError:  # pragma: no cover - older supabase-py
    from gotrue.errors import AuthApiError  # type: ignore

__all__ = [
    "AuthApiError", "Client", "create_client", "get_service_client",
    "create_anon_client", "revoke_session",
]

from app.core.config import get_settings


@lru_cache
def get_service_client() -> Client:
    """Service-role client (bypasses RLS). Session auth methods are forbidden
    here; the service-key admin APIs (auth.admin.*) are the intended use."""
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def create_anon_client() -> Client:
    """Fresh, stateless anon client per call — all user auth flows
    (sign_up, sign_in, get_user, refresh) go through this."""
    settings = get_settings()
    return create_client(settings.supabase_url, settings.supabase_anon_key)


def revoke_session(access_token: str) -> None:
    """Revoke a user's refresh token via GoTrue /logout. The SDK's sign_out()
    only works on its own stored session — this backend never keeps one."""
    settings = get_settings()
    try:
        httpx.post(
            f"{settings.supabase_url}/auth/v1/logout",
            params={"scope": "global"},
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {access_token}",
            },
            timeout=15,
        )
    except httpx.HTTPError:
        pass  # logout is best-effort; the client clears storage regardless (specs/03)
