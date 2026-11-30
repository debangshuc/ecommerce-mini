"""Sell router — create/manage listings + image upload (specs/03; FR-14–FR-16).

All endpoints require authentication. Ownership is enforced server-side:
non-owners get 403, missing products 404."""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from postgrest.exceptions import APIError

from app.api.deps import get_current_user, uuid_or_404
from app.schemas.auth import MessageResponse
from app.schemas.catalog import ProductOut
from app.schemas.sell import ListingOut, ProductCreateRequest, ProductUpdateRequest, UploadResponse
from app.services.products import (
    create_product,
    delete_product,
    get_product_row,
    my_listings,
    serialize_product,
    update_product,
    validate_update,
)
from app.services.profile import is_student_verified
from app.services.storage import UploadError, upload_image

router = APIRouter(tags=["sell"])


def _verified(current: dict) -> bool:
    return is_student_verified(current["profile"])


def _own_product_or_error(product_id: str, current: dict) -> dict:
    """404 for missing products, 403 when the caller isn't the seller."""
    product_id = uuid_or_404(product_id)
    row = get_product_row(product_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if row["seller_id"] != current["profile"]["id"]:
        raise HTTPException(status_code=403, detail="You can only manage your own listings")
    return row


@router.post("/products", response_model=ProductOut, response_model_exclude_none=True)
def create_listing(
    body: ProductCreateRequest,
    current: dict = Depends(get_current_user),
) -> ProductOut:
    try:
        row = create_product(current["profile"]["id"], body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except APIError:
        raise HTTPException(status_code=503, detail="Could not create the listing — try again")
    return ProductOut(**serialize_product(row, _verified(current)))


@router.patch("/products/{product_id}", response_model=ProductOut, response_model_exclude_none=True)
def patch_listing(
    product_id: str,
    body: ProductUpdateRequest,
    current: dict = Depends(get_current_user),
) -> ProductOut:
    row = _own_product_or_error(product_id, current)
    # None values cannot be applied to NOT NULL columns — drop them so a
    # client-sent null can't surface as a 500 (audited: R3a).
    patch = {key: value for key, value in body.model_dump(exclude_unset=True).items() if value is not None}
    try:
        validate_update(patch)
        updated = update_product(row, patch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except APIError:
        raise HTTPException(status_code=503, detail="Could not update the listing — try again")
    return ProductOut(**serialize_product(updated, _verified(current)))


@router.delete("/products/{product_id}", response_model=MessageResponse)
def delete_listing(
    product_id: str,
    current: dict = Depends(get_current_user),
) -> MessageResponse:
    row = _own_product_or_error(product_id, current)
    try:
        delete_product(row["id"])
    except APIError:
        raise HTTPException(status_code=503, detail="Could not delete the listing — try again")
    return MessageResponse()


@router.get("/my/listings", response_model=list[ListingOut], response_model_exclude_none=True)
def my_listings_endpoint(current: dict = Depends(get_current_user)) -> list[ListingOut]:
    return [
        ListingOut(**item)
        for item in my_listings(current["profile"]["id"], _verified(current))
    ]


@router.post("/uploads/image", response_model=UploadResponse)
def upload_image_endpoint(
    file: UploadFile = File(...),
    current: dict = Depends(get_current_user),
) -> UploadResponse:
    if file.size is not None and file.size > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image exceeds the 5 MB limit")
    data = file.file.read()
    try:
        url = upload_image(data, file.content_type, current["profile"]["id"])
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:  # storage SDK raises its own hierarchy (storage3), not APIError
        raise HTTPException(status_code=502, detail="Image upload failed — try again")
    return UploadResponse(url=url)
