"""Pluggable SMS delivery (specs/00 decision 2: mock for the demo)."""

import logging
from typing import Protocol

from app.core.config import get_settings
from app.core.security import OTP_TTL_MINUTES

logger = logging.getLogger("campuscart.sms")


class SmsProvider(Protocol):
    def send_otp(self, phone: str, code: str) -> None: ...


class ConsoleSmsProvider:
    """Demo default: logs the OTP instead of sending a real SMS."""

    def send_otp(self, phone: str, code: str) -> None:
        logger.info("MOCK SMS -> %s: OTP %s (valid %d minutes)", phone, code, OTP_TTL_MINUTES)


def get_sms_provider() -> SmsProvider:
    name = get_settings().sms_provider
    if name == "console":
        return ConsoleSmsProvider()
    raise ValueError(f"unknown SMS_PROVIDER: {name!r}")
