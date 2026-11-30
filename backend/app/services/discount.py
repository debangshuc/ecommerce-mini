"""Student discount math (FR-8/FR-9): Decimal with ROUND_HALF_UP — never float round().

  discountedPrice = roundHalfUp(price x (1 - STUDENT_DISCOUNT_PERCENT / 100))
  unit discount   = price - discountedPrice          (FR-9)
"""

from decimal import ROUND_HALF_UP, Decimal

from app.core.config import get_settings

_CENT = Decimal("0.01")


def discounted_price(price) -> float:
    pct = Decimal(get_settings().student_discount_percent)
    value = (Decimal(str(price)) * (Decimal(1) - pct / Decimal(100))).quantize(
        _CENT, rounding=ROUND_HALF_UP
    )
    return float(value)
