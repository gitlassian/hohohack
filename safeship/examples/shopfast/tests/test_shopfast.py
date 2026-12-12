"""ShopFast unit tests (synthetic demo project)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.authentication.tokens import SessionClaims, is_session_active, verify_hmac_signature
from services.orders.workflow import can_transition_order
from services.payments.calculator import LineItem, calculate_payment_quote, calculate_subtotal


def test_calculate_subtotal() -> None:
    items = [LineItem("SKU-001", 1500, 2), LineItem("SKU-002", 500, 1)]
    assert calculate_subtotal(items) == 3500


def test_calculate_payment_quote_no_discount() -> None:
    items = [LineItem("SKU-001", 10000, 1)]
    quote = calculate_payment_quote(items, discount_percent=0.0, tax_rate=0.08)
    assert quote.subtotal_cents == 10000
    assert quote.discount_cents == 0
    assert quote.tax_cents == 800
    assert quote.total_cents == 10800


def test_auth_session_active() -> None:
    claims = SessionClaims(user_id="usr_001", role="developer", issued_at=100, expires_at=200)
    assert is_session_active(claims, 150) is True
    assert is_session_active(claims, 250) is False
    assert verify_hmac_signature(b"hello", "deadbeef", b"synthetic-key") is False


def test_order_transitions() -> None:
    assert can_transition_order("PENDING", "PAID") is True
    assert can_transition_order("CANCELLED", "PAID") is False
