"""Orders router — thin (specs/03 orders section; FR-9, FR-17–FR-19, FR-25).

POST /api/orders and GET /api/orders both require authentication; GET is
scoped to the buyer."""

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError

from app.api.deps import get_current_user
from app.schemas.orders import OrderCreateRequest, OrderOut
from app.services.orders import (
    OrderError,
    OrderConflict,
    ProductNotFoundInOrder,
    create_order,
    list_orders,
)
from app.services.profile import is_student_verified

router = APIRouter(tags=["orders"])


@router.post("/orders", response_model=OrderOut)
def place_order(
    body: OrderCreateRequest,
    current: dict = Depends(get_current_user),
) -> OrderOut:
    verified = is_student_verified(current["profile"])
    try:
        return OrderOut(**create_order(current["profile"]["id"], verified, body))
    except ProductNotFoundInOrder as exc:
        raise HTTPException(status_code=404, detail=f"Product not found: {exc}")
    except OrderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except OrderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except APIError:
        raise HTTPException(status_code=503, detail="Could not place the order — try again")


@router.get("/orders", response_model=list[OrderOut])
def my_orders(current: dict = Depends(get_current_user)) -> list[OrderOut]:
    return [OrderOut(**order) for order in list_orders(current["profile"]["id"])]
