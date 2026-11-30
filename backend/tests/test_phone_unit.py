"""Unit tests for app.core.phone.normalize_phone — pure function, no I/O."""

import pytest

from app.core.phone import normalize_phone

VALID_CASES = [
    ("9876543210", "9876543210"),
    ("+919876543210", "9876543210"),
    ("91 98765 43210", "9876543210"),
    ("+91-98765-43210", "9876543210"),
    ("(+91) 9876543210", "9876543210"),
]

INVALID_CASES = [
    "12345",  # too short
    "1234567890",  # 10 digits but starts with 1
    "0987654321",  # 10 digits but starts with 0
    "98765432101",  # 11 digits, no 91 prefix
    "98765432ab",  # letters
    "",  # empty
    "98765 4321O",  # letter O instead of zero
]


@pytest.mark.parametrize(("raw", "expected"), VALID_CASES)
def test_valid_formats_normalize_to_10_digits(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", INVALID_CASES)
def test_invalid_formats_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_phone(raw)
