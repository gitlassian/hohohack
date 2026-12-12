"""ShopFast Payment Gateway Client — synthetic demo component."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class GatewayHealth:
    service: str
    status: str
    timeout_ms: int
    retry_limit: int
    credential_configured: bool


def get_payment_gateway_health() -> GatewayHealth:
    """Return non-sensitive payment gateway operational status."""
    timeout_ms = int(os.environ.get("SHOPFAST_PAYMENT_TIMEOUT_MS", "2500"))
    retry_limit = int(os.environ.get("SHOPFAST_PAYMENT_RETRY_LIMIT", "3"))
    credential_configured = bool(os.environ.get("SHOPFAST_PAYMENT_API_KEY"))
    return GatewayHealth(
        service="payments",
        status="DEGRADED" if timeout_ms < 3000 else "HEALTHY",
        timeout_ms=timeout_ms,
        retry_limit=retry_limit,
        credential_configured=credential_configured,
    )
