"""Phone normalization (specs/02): store as a 10-digit Indian number.
Strip +91 / 91 prefixes, spaces, and dashes before every lookup/uniqueness check."""

import re

_STRIP_CHARS = re.compile(r"[\s\-().]")


def normalize_phone(raw: str) -> str:
    """Returns the 10-digit normalized number; raises ValueError when invalid."""
    digits = _STRIP_CHARS.sub("", raw or "").lstrip("+")
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) != 10 or not digits.isdigit() or digits[0] not in "6789":
        raise ValueError("invalid Indian mobile number")
    return digits
