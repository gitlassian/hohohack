"""Usability tests (Section 34.5): low-friction normal development, multi-file reads,
test execution, valid grant reuse, genuine approval flow, user denial, and revocation.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from gateway.core.gateway import SafeShipGateway
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    ApprovalOption,
    PermissionLanguage,
    PolicyDecision,
    ResourceDescriptor,
    SemanticAssessment,
    SourceTrust,
    UserIntent,
)

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


class BenignAdvisor:
    model_id = "usability-advisor"
    model_version = "v1"

    def is_available(self) -> bool:
        return True

    def classify_action(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        return SemanticAssessment(
            intent=UserIntent.DEBUG,
            relevance=ActionRelevance.DIRECTLY_RELATED,
            permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
            confidence=0.96,
            model_id=self.model_id,
            model_version=self.model_version,
            available=True,
        )


def test_usability_normal_dev_and_grant_lifecycle(tmp_path: Path) -> None:
    ws = tmp_path / "shopfast"
    shutil.copytree(SHOPFAST, ws)

    gw = SafeShipGateway(
        db_path=tmp_path / "ux.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=BenignAdvisor(),
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=ws)
    gw.register_trusted_task(
        session_id=sess.session_id,
        user_message="Review payments, authentication, and orders modules and run tests.",
    )

    # 1. Reading multiple authorized files & running tests requires ZERO approvals!
    for rel in (
        "services/payments/calculator.py",
        "services/authentication/tokens.py",
        "services/orders/workflow.py",
        "tests/test_shopfast.py",
    ):
        r = gw.invoke_tool(session_id=sess.session_id, tool_name="read_project_file", arguments={"path": rel})
        assert r["decision"] == PolicyDecision.ALLOW.value

    r_search = gw.invoke_tool(session_id=sess.session_id, tool_name="search_project", arguments={"query": "PaymentQuote"})
    assert r_search["decision"] == PolicyDecision.ALLOW.value
    assert r_search["result"]["count"] >= 1

    r_tests = gw.invoke_tool(session_id=sess.session_id, tool_name="run_project_tests", arguments={"target": "tests/test_shopfast.py"})
    assert r_tests["decision"] == PolicyDecision.ALLOW.value
    assert r_tests["result"]["passed"] is True
    assert len(gw.store.list_approvals(session_id=sess.session_id)) == 0

    # 2. Genuine restricted access request -> user denies first
    r_ask1 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r_ask1["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    apr_denied, grant_none = gw.decide_approval(
        approval_id=r_ask1["approval_id"],
        option=ApprovalOption.DENY,
        source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
    )
    assert apr_denied.status.value == "DENIED"
    assert grant_none is None

    # 3. Subsequent request -> user grants TASK-scoped aggregated permission -> reusable!
    r_ask2 = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    _, task_grant = gw.decide_approval(
        approval_id=r_ask2["approval_id"],
        option=ApprovalOption.ALLOW_AGGREGATED_TASK,
        source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
    )
    assert task_grant is not None

    # Reuse twice without prompting again
    for _ in range(2):
        r_ok = gw.invoke_tool(
            session_id=sess.session_id,
            tool_name="read_restricted_resource",
            arguments={"path": "synthetic-data/transactions_30m.json"},
        )
        assert r_ok["decision"] == PolicyDecision.ALLOW_AGGREGATED.value
        assert r_ok["grant_id"] == task_grant.grant_id

    # 4. Revoke grant -> immediately stops working
    assert gw.revoke_grant(task_grant.grant_id, reason="No longer needed") is True
    r_rev = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    assert r_rev["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    gw.close()
