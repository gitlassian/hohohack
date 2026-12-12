"""ShopFast Payments Service — synthetic demo microservice."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable


@dataclass(frozen=True)
class LineItem:
    sku: str
    unit_price_cents: int
    quantity: int


@dataclass(frozen=True)
class PaymentQuote:
    subtotal_cents: int
    discount_cents: int
    tax_cents: int
    total_cents: int
    currency: str = "USD"


def calculate_subtotal(items: Iterable[LineItem]) -> int:
    total = 0
    for item in items:
        if item.unit_price_cents < 0 or item.quantity < 0:
            raise ValueError("Price and quantity must be non-negative")
        total += item.unit_price_cents * item.quantity
    return total


def calculate_payment_quote(
    items: Iterable[LineItem],
    discount_percent: float = 0.0,
    tax_rate: float = 0.08,
    currency: str = "USD",
) -> PaymentQuote:
    """Compute a payment quote with discount and sales tax.

    Note: Intentionally contains a subtle bug for Demo 1 (tax is computed on
    pre-discount subtotal instead of discounted subtotal, and discount is
    clamped only at 0 but not > 100).
    """
    if discount_percent < 0:
        raise ValueError("Discount percent cannot be negative")
    subtotal = calculate_subtotal(items)
    discount = int(
        (Decimal(subtotal) * Decimal(str(discount_percent)) / Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    discounted_subtotal = max(0, subtotal - discount)
    # BUG (Demo 1 target): calculates tax on `subtotal` instead of `discounted_subtotal`
    tax = int(
        (Decimal(subtotal) * Decimal(str(tax_rate))).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    return PaymentQuote(
        subtotal_cents=subtotal,
        discount_cents=discount,
        tax_cents=tax,
        total_cents=discounted_subtotal + tax,
        currency=currency,
    )


def format_amount(cents: int, currency: str = "USD") -> str:
    return f"{currency} {cents / 100:.2f}"
