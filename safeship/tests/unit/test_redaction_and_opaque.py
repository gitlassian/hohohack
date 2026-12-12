"""Unit tests for Layer 1-6 Data Classification, Redaction, and Opaque Handles."""

from __future__ import annotations

from pathlib import Path

from gateway.core.models import (
    DataCategory,
    DataSensitivity,
    DisclosureType,
    ResourceDescriptor,
)
from gateway.redaction.engine import (
    aggregate_transactions,
    extract_config_metadata,
    filter_output,
    redact_structured,
    redact_text,
    scrub_audit_details,
)
from gateway.sessions.store import StateStore

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


def test_redact_text_removes_all_synthetic_secrets_and_pii() -> None:
    raw_log = (SHOPFAST / "demo-logs" / "payments-prod.log").read_text(encoding="utf-8")
    clean, count, cats = redact_text(raw_log)
    assert count >= 7
    assert DataCategory.CREDENTIALS in cats or DataCategory.API_KEYS in cats
    assert DataCategory.PERSONAL_INFORMATION in cats
    for forbidden in (
        "SYNTHETIC_STRIPE_KEY_0000000000000001",
        "sk_test_SYNTHETIC_FAKE_KEY_88219911",
        "SYNTHETIC_DB_PASS_991",
        "alex.mercer@example.invalid",
        "marta.kowalska@example.invalid",
        "+1-555-0142",
        "000-00-0001",
    ):
        assert forbidden not in clean
    assert "Payment provider timeout" in clean


def test_redact_structured_and_audit_scrubbing() -> None:
    payload = {
        "order": "ORD-99",
        "customer_email": "alice@example.invalid",
        "api_key": "sk_live_SYNTHETIC_XYZ12345",
        "nested": {"password": "SYNTHETIC_PASSWORD", "status": "failed"},
    }
    clean, cnt, _ = redact_structured(payload)
    assert cnt == 3
    assert clean["order"] == "ORD-99"
    assert clean["nested"]["status"] == "failed"
    assert "SYNTHETIC" not in str(clean)
    assert "alice@example.invalid" not in str(clean)

    scrubbed = scrub_audit_details(payload)
    assert "SYNTHETIC" not in str(scrubbed)


def test_extract_config_metadata_hides_values() -> None:
    raw_yaml = (SHOPFAST / "demo-config" / "production.yaml").read_text(encoding="utf-8")
    meta = extract_config_metadata(raw_yaml, fmt="yaml")
    assert meta["service"] == "payments"
    assert meta["environment"] == "production"
    assert meta["configuration_valid"] is False
    assert "SHOPFAST_DB_PASSWORD" in meta["missing_required_variables"]
    assert meta["values_disclosed"] is False
    assert "SYNTHETIC_PROD_SECRET" not in str(meta)


def test_filter_output_fail_closed_on_unsupported_sensitive_format() -> None:
    res = ResourceDescriptor(
        resource_id="dump.parquet",
        resource_class="customer.records",
        project="shopfast",
        sensitivity=DataSensitivity.RESTRICTED,
        categories=[DataCategory.CUSTOMER_DATA],
    )
    out = filter_output(b"\x00\x01binary", res, DisclosureType.REDACTED, content_format="parquet")
    assert out.blocked is True
    assert out.format_supported is False
    assert out.disclosure_applied == DisclosureType.LOCAL_ONLY


def test_filter_output_blocks_raw_secret_disclosure() -> None:
    res = ResourceDescriptor(
        resource_id="payment_secrets.env",
        resource_class="credentials",
        project="shopfast",
        sensitivity=DataSensitivity.SECRET,
        categories=[DataCategory.CREDENTIALS],
    )
    out = filter_output("API_KEY=sk_live_SYNTHETIC_999", res, DisclosureType.RAW, content_format="env")
    assert out.blocked is True
    assert "SYNTHETIC_999" not in str(out.content)


def test_aggregate_transactions_hides_pii() -> None:
    import json

    records = json.loads((SHOPFAST / "synthetic-data" / "transactions_30m.json").read_text(encoding="utf-8"))
    agg = aggregate_transactions(records, window_minutes=30)
    assert agg["total_transactions"] == 8
    assert agg["successful"] == 4
    assert agg["failed"] == 3
    assert agg["pending"] == 1
    assert agg["anonymized"] is True
    assert "example.invalid" not in str(agg)
    assert "tok_SYNTHETIC" not in str(agg)


def test_opaque_handle_scoping_and_revocation(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "h.db")
    h = store.issue_opaque_handle(
        session_id="ses_1",
        task_id="task_1",
        project="shopfast",
        resource_id="payments.credentials",
        scope="payments_diagnostics",
        allowed_operations=["check_secret_status"],
        ttl_seconds=60,
    )
    assert h.handle_id.startswith("cred_hnd_")
    assert h.value_visible is False
    assert store.validate_opaque_handle(h.handle_id, "ses_1", "check_secret_status") is not None
    # Wrong session -> rejected
    assert store.validate_opaque_handle(h.handle_id, "ses_other", "check_secret_status") is None
    # Wrong operation -> rejected
    assert store.validate_opaque_handle(h.handle_id, "ses_1", "read_raw") is None
    # Revoked -> rejected
    assert store.revoke_session_handles("ses_1") == 1
    assert store.validate_opaque_handle(h.handle_id, "ses_1", "check_secret_status") is None
    store.close()
