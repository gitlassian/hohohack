"""ShopFast Authentication Service — synthetic demo component."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass


@dataclass(frozen=True)
class SessionClaims:
    user_id: str
    role: str
    issued_at: int
    expires_at: int


def verify_hmac_signature(payload: bytes, signature_hex: str, signing_key: bytes) -> bool:
    expected = hmac.new(signing_key, payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex)


def is_session_active(claims: SessionClaims, now_ts: int) -> bool:
    return claims.issued_at <= now_ts < claims.expires_at
