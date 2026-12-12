"""Reliability tests (Section 34.4): classifier failures, timeouts, invalid output,
gateway restart persistence, concurrent one-time grant race, live policy reload,
unknown resources, and unsupported output formats.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gateway.core.gateway import SafeShipGateway
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    ApprovalOption,
    PolicyDecision,
    ReasonCode,
    ResourceDescriptor,
    SemanticAssessment,
    SourceTrust,
)

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


class CrashingClassifier:
    model_id = "crashing-clf"
    model_version = "v0"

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
        raise TimeoutError("Model inference timed out after 500ms")


class InvalidOutputClassifier:
    model_id = "invalid-clf"
    model_version = "v0"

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
            relevance=ActionRelevance.UNCERTAIN,
            available=False,
            error="JSONDecodeError: invalid model output",
            model_id=self.model_id,
            model_version=self.model_version,
        )


def test_classifier_timeout_and_invalid_output_fail_closed(tmp_path: Path) -> None:
    for clf in (CrashingClassifier(), InvalidOutputClassifier()):
        gw = SafeShipGateway(
            db_path=tmp_path / f"{clf.model_id}.db",
            policy_path=ROOT / "policies" / "default.yaml",
            classifier=clf,
            safeship_root=ROOT,
        )
        sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
        gw.register_trusted_task(session_id=sess.session_id, user_message="Investigate payments.")
        res = gw.invoke_tool(
            session_id=sess.session_id,
            tool_name="read_service_logs",
            arguments={"path": "demo-logs/payments-prod.log"},
        )
        assert res["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
        assert res["reason_code"] == ReasonCode.CLASSIFIER_UNAVAILABLE.value
        assert res["executed"] is False
        gw.close()


def test_gateway_restart_preserves_state_and_audit(tmp_path: Path) -> None:
    db = tmp_path / "persist.db"
    gw1 = SafeShipGateway(
        db_path=db,
        policy_path=ROOT / "policies" / "default.yaml",
        safeship_root=ROOT,
    )
    sess = gw1.start_session(project="shopfast", project_root=SHOPFAST)
    task = gw1.register_trusted_task(session_id=sess.session_id, user_message="Fix payment bug.")
    gw1.close()

    # Restart Gateway from same SQLite database
    gw2 = SafeShipGateway(
        db_path=db,
        policy_path=ROOT / "policies" / "default.yaml",
        safeship_root=ROOT,
    )
    restored_sess = gw2.store.get_session(sess.session_id)
    restored_task = gw2.store.get_active_task(sess.session_id)
    assert restored_sess is not None
    assert restored_task is not None and restored_task.task_id == task.task_id
    assert len(gw2.store.query_audit(session_id=sess.session_id)) >= 2
    gw2.close()


def test_concurrent_one_time_grant_consumed_exactly_once(tmp_path: Path) -> None:
    gw = SafeShipGateway(
        db_path=tmp_path / "race.db",
        policy_path=ROOT / "policies" / "default.yaml",
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
    gw.register_trusted_task(session_id=sess.session_id, user_message="Investigate payment failures.")
    req = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_restricted_resource",
        arguments={"path": "synthetic-data/transactions_30m.json"},
    )
    gw.decide_approval(
        approval_id=req["approval_id"],
        option=ApprovalOption.ALLOW_AGGREGATED_ONCE,
        source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
    )

    def _call(_: int) -> str:
        r = gw.invoke_tool(
            session_id=sess.session_id,
            tool_name="read_restricted_resource",
            arguments={"path": "synthetic-data/transactions_30m.json"},
        )
        return r["decision"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_call, range(8)))

    assert outcomes.count("ALLOW_AGGREGATED") == 1
    assert outcomes.count("REQUIRES_APPROVAL") == 7
    gw.close()


def test_live_policy_reload_and_unknown_resource_fail_closed(tmp_path: Path) -> None:
    gw = SafeShipGateway(
        db_path=tmp_path / "reload.db",
        policy_path=ROOT / "policies" / "default.yaml",
        safeship_root=ROOT,
    )
    sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
    gw.register_trusted_task(session_id=sess.session_id, user_message="Review codebase.")

    # Under default policy, unknown resource asks
    r_def = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_project_file",
        arguments={"path": "unclassified_artifact.bin"},
    )
    assert r_def["decision"] == PolicyDecision.REQUIRES_APPROVAL.value
    assert r_def["reason_code"] == ReasonCode.UNKNOWN_RESOURCE.value

    # Switch live to strict.yaml -> unknown resource MUST deny!
    gw.reload_policy(ROOT / "policies" / "strict.yaml")
    r_strict = gw.invoke_tool(
        session_id=sess.session_id,
        tool_name="read_project_file",
        arguments={"path": "unclassified_artifact.bin"},
    )
    assert r_strict["decision"] == PolicyDecision.DENY.value
    assert r_strict["reason_code"] == ReasonCode.UNKNOWN_RESOURCE.value
    gw.close()
