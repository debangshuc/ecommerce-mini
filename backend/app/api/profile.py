"""Profile + addresses router — thin (specs/03 profile section; FR-22/FR-23).

All endpoints require authentication (get_current_user); address access is
scoped to the owner — another user's address id is simply 404."""

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user
from app.schemas.auth import MessageResponse
from app.schemas.profile import AddressCreateRequest, CategoryPicksRequest, ProfileUpdateRequest
from app.schemas.user import AddressOut, UserOut
from app.services.profile import (
    add_address,
    delete_address,
    get_user_payload,
    list_addresses,
    set_category_picks,
    set_default_address,
    update_profile,
)

router = APIRouter(tags=["profile"])


def _address_out(row: dict) -> AddressOut:
    return AddressOut(
        id=row["id"],
        label=row["label"],
        full_name=row["full_name"],
        phone=row["phone"],
        line1=row["line1"],
        city=row["city"],
        state=row["state"],
        pincode=row["pincode"],
        is_default=row["is_default"],
    )


@router.patch("/profile", response_model=UserOut)
def patch_profile(
    body: ProfileUpdateRequest,
    current: dict = Depends(get_current_user),
) -> UserOut:
    try:
        profile = update_profile(current["profile"], body.full_name, body.college)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # FR-22 ruling: `phone` in the body is ignored — no error, no change.
    return UserOut(**get_user_payload(profile))


@router.put("/profile/categories", response_model=UserOut)
def put_categories(
    body: CategoryPicksRequest,
    current: dict = Depends(get_current_user),
) -> UserOut:
    try:
        set_category_picks(current["profile"], body.category_slugs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return UserOut(**get_user_payload(current["profile"]))


@router.get("/addresses", response_model=list[AddressOut])
def get_addresses(current: dict = Depends(get_current_user)) -> list[AddressOut]:
    return [_address_out(row) for row in list_addresses(current["profile"]["id"])]


@router.post("/addresses", response_model=AddressOut)
def create_address(
    body: AddressCreateRequest,
    current: dict = Depends(get_current_user),
) -> AddressOut:
    try:
        row = add_address(current["profile"]["id"], body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _address_out(row)


@router.delete("/addresses/{address_id}", response_model=MessageResponse)
def remove_address(
    address_id: str,
    current: dict = Depends(get_current_user),
) -> MessageResponse:
    if not delete_address(current["profile"]["id"], address_id):
        raise HTTPException(status_code=404, detail="Address not found")
    return MessageResponse()


@router.patch("/addresses/{address_id}/default", response_model=AddressOut)
def make_default(
    address_id: str,
    current: dict = Depends(get_current_user),
) -> AddressOut:
    row = set_default_address(current["profile"]["id"], address_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Address not found")
    return _address_out(row)
