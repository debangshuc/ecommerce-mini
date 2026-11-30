"""Listing image uploads to Supabase Storage (specs/03: multipart, ≤5 MB, public bucket)."""

import uuid as _uuid

from app.services.supabase import get_service_client

ALLOWED_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MAX_BYTES = 5 * 1024 * 1024
BUCKET = "product-images"


class UploadError(Exception):
    """Client-side upload problem (type/size) — mapped to 400 by the router."""


def upload_image(data: bytes, content_type: str | None, user_id: str) -> str:
    """Store the image under `{user_id}/<random>.<ext>` and return its public URL."""
    ext = ALLOWED_TYPES.get((content_type or "").lower().split(";")[0])
    if ext is None:
        raise UploadError("Only PNG, JPG or WebP images are allowed")
    if not data:
        raise UploadError("Empty file")
    if len(data) > MAX_BYTES:
        raise UploadError("Image exceeds the 5 MB limit")

    path = f"{user_id}/{_uuid.uuid4().hex}.{ext}"
    storage = get_service_client().storage.from_(BUCKET)
    storage.upload(path, data, {"content-type": content_type, "upsert": "false"})
    return storage.get_public_url(path)
