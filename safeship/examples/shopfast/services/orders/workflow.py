"""ShopFast Orders Service — synthetic demo component."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    status: str
    item_count: int
    total_cents: int


def can_transition_order(current: str, target: str) -> bool:
    allowed = {
        "PENDING": {"PAID", "CANCELLED"},
        "PAID": {"FULFILLED", "REFUNDED"},
        "FULFILLED": {"REFUNDED"},
        "CANCELLED": set(),
        "REFUNDED": set(),
    }
    return target in allowed.get(current, set())
