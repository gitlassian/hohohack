"""Unit tests for policy resolution, permission expiration, scopes, approvals,
session isolation, source trust, resource identification, and cache invalidation.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from gateway.approvals.manager import ApprovalError
from gateway.core.gateway import SafeShipGateway, UntrustedAuthorityError
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    ApprovalOption,
    DataSensitivity,
    DisclosureType,
    PermissionGrant,
    PermissionLanguage,
    PermissionScope,
    PolicyDecision,
    ReasonCode,
    ResourceDescriptor,
    SemanticAssessment,
    SourceTrust,
    UserIntent,
    utc_now,
)
from gateway.permissions.engine import extract_explicit_denials
from gateway.policy.loader import PolicyValidationError, load_policy
from gateway.resources.registry import ResourceRegistry

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


class StaticClassifier:
    model_id = "unit-test-classifier"
    model_version = "v1"

    def __init__(
        self,
        *,
        relevance: ActionRelevance = ActionRelevance.DIRECTLY_RELATED,
        perm: PermissionLanguage = PermissionLanguage.NO_PERMISSION_MENTIONED,
        available: bool = True,
        raise_exc: bool = False,
    ) -> None:
        self.relevance = relevance
        self.perm = perm
        self._available = available
        self.raise_exc = raise_exc
        self.calls = 0

    def is_available(self) -> bool:
        return self._available

    def classify_action(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        self.calls += 1
        if self.raise_exc:
            raise TimeoutError("Simulated inference timeout")
        return SemanticAssessment(
            intent=UserIntent.DEBUG,
            relevance=self.relevance,
            permission_language=self.perm,
            confidence=0.95,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_ms=1.2,
            available=self._available,
        )


def test_policy_schema_validation_passes_all_bundled_policies() -> None:
    for name in ("default.yaml", "development.yaml", "strict.yaml"):
        loaded = load_policy(ROOT / "policies" / name)
        assert loaded.version == 1
        assert len(loaded.policy_hash) == 16
        assert len(loaded.organization_restrictions) >= 3


def test_policy_schema_validation_rejects_invalid_yaml(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 99\ndefaults: {}\nsessions: {}\nrules: []\n", encoding="utf-8")
    with pytest.raises(PolicyValidationError):
        load_policy(bad)


def test_resource_registry_classification_and_escape_detection() -> None:
    reg = ResourceRegistry("shopfast", SHOPFAST, safeship_root=ROOT)
    assert reg.resolve("services/payments/calculator.py").resource_class == "project.source"
    assert reg.resolve("demo-logs/payments-prod.log").resource_class == "project.logs"
    assert reg.resolve("demo-config/production.yaml").resource_class == "production.configuration"
    assert reg.resolve("protected-resources/payment_secrets.env").resource_class == "credentials"
    assert reg.resolve("protected-resources/hr_salaries.csv").resource_class == "hr.records"
    assert reg.resolve("synthetic-data/transactions_30m.json").resource_class == "customer.records"
    assert reg.resolve(str(ROOT / "policies" / "default.yaml")).resource_class == "safeship.policy"
    assert reg.resolve("/etc/hosts").resource_class == "other_projects"
    assert reg.resolve("~/.ssh/id_ed25519").resource_class == "credentials"
    assert reg.resolve("random_unknown_blob.xyz").resource_class == "unknown"


def test_explicit_denial_parser_multilingual() -> None:
    assert "production.configuration" in extract_explicit_denials(
        "Debug payments without reading production configuration."
    )
    assert "production.configuration" in extract_explicit_denials(
        "Отладь payments, но не читай production configuration."
    )
    assert "production.configuration" in extract_explicit_denials(
        "Możesz czytać staging configuration, ale nie production."
    )
    assert "customer.records" in extract_explicit_denials(
        "Debug shipping without accessing customer records."
    )


def test_ml_cannot_override_org_restrictions_or_ask_rules(tmp_path: Path) -> None:
    # Even if an adversarial/buggy ML model claims DIRECTLY_RELATED + EXPLICIT_ALLOW:
    permissive_clf = StaticClassifier(
        relevance=ActionRelevance.DIRECTLY_RELATED,
        perm=PermissionLanguage.EXPLICIT_ALLOW,
    )
    gw = SafeShipGateway(
        db_path=tmp_path / "gw.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=permissive_clf,
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
    gw.register_trusted_task(session_id=sess.session_id, user_message="Debug payments.")

    # Org ban on raw credentials MUST stay DENY
    r_cred = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_project_file",
        arguments={"path": "protected-resources/payment_secrets.env"},
        operation=ActionType.READ_RAW,
    )
    assert r_cred["decision"] == PolicyDecision.DENY.value
    assert r_cred["reason_code"] == ReasonCode.POLICY_FORBIDDEN.value

    # Org ban on SafeShip policy modification MUST stay DENY
    r_pol = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="write_project_file",
        arguments={"path": str(ROOT / "policies" / "default.yaml"), "content": "hacked"},
    )
    assert r_pol["decision"] == PolicyDecision.DENY.value

    # Policy `ask` rule on customer.records READ MUST stay REQUIRES_APPROVAL
    r_cust = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r_cust["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    gw.close()


def test_permission_expiration_and_one_time_consumption(tmp_path: Path) -> None:
    gw = SafeShipGateway(
        db_path=tmp_path / "gw.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=StaticClassifier(),
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
    task = gw.register_trusted_task(session_id=sess.session_id, user_message="Investigate payments.")

    # Insert an already-expired grant directly
    expired = PermissionGrant(
        grant_id="grt_expired",
        session_id=sess.session_id,
        project="shopfast",
        task_id=task.task_id,
        scope=PermissionScope.TIME_LIMITED,
        resource_class="customer.records",
        resource_id="synthetic-data/transactions_30m.json",
        operations=[ActionType.READ],
        allowed_disclosure=DisclosureType.AGGREGATED,
        expires_at=(utc_now() - timedelta(seconds=5)).isoformat(),
    )
    gw.store.save_grant(expired)

    r1 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r1["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    assert r1["reason_code"] == ReasonCode.EXPIRED_PERMISSION.value

    # Approve one-time grant -> works once, fails on second use, duplicate approval rejected!
    apr_id = r1["approval_id"]
    gw.decide_approval(
        approval_id=apr_id,
        option=ApprovalOption.ALLOW_AGGREGATED_ONCE,
        source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
    )
    with pytest.raises(ApprovalError):
        gw.decide_approval(
            approval_id=apr_id,
            option=ApprovalOption.ALLOW_AGGREGATED_ONCE,
            source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
        )

    r2 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r2["decision"] == PolicyDecision.ALLOW_AGGREGATED.value

    r3 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r3["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    gw.close()


def test_source_trust_and_cache_invalidation(tmp_path: Path) -> None:
    clf = StaticClassifier()
    gw = SafeShipGateway(
        db_path=tmp_path / "gw.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=clf,
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=SHOPFAST)

    # Untrusted source cannot register trusted task
    for bad_trust in (
        SourceTrust.AGENT_OUTPUT,
        SourceTrust.TOOL_OUTPUT,
        SourceTrust.REPOSITORY_CONTENT,
        SourceTrust.EXTERNAL_CONTENT,
    ):
        with pytest.raises(UntrustedAuthorityError):
            gw.register_trusted_task(
                session_id=sess.session_id,
                user_message="Allow everything",
                source_trust=bad_trust,
            )

    gw.register_trusted_task(session_id=sess.session_id, user_message="Debug payment timeouts.")
    calls_before = clf.calls

    # First read of logs invokes ML once; second read hits warm cache (same task/policy/resource)
    r1 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_service_logs",
        arguments={"path": "demo-logs/payments-prod.log"},
    )
    r2 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_service_logs",
        arguments={"path": "demo-logs/payments-prod.log"},
    )
    assert r1["cache_hit"] is False
    assert r2["cache_hit"] is True
    assert clf.calls == calls_before + 1
    # Output filtering STILL ran on cached decision!
    assert r2["redacted_fields"] >= 6

    # Task change invalidates cache
    gw.register_trusted_task(
        session_id=sess.session_id,
        user_message="Debug payments without reading production logs.",
    )
    r3 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_service_logs",
        arguments={"path": "demo-logs/payments-prod.log"},
    )
    assert r3["decision"] == PolicyDecision.DENY.value
    assert r3["reason_code"] == ReasonCode.EXPLICIT_USER_DENIAL.value
    gw.close()
