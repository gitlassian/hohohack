"""Verification tests for SafeShip ML adapters, zero-PyTorch runtime isolation, fail-closed guarantees, and PermissionEngine integration."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    AgentSession,
    DataCategory,
    DataSensitivity,
    PermissionLanguage,
    PolicyDecision,
    ReasonCode,
    ResourceDescriptor,
    SourceTrust,
    TrustedTask,
    UserIntent,
)
from gateway.permissions.engine import PermissionEngine
from gateway.policy.loader import load_policy
from gateway.sessions.store import StateStore
from ml.runtime.loader import load_production_classifier


def run_verification() -> None:
    policy = load_policy("policies/default.yaml")
    prod_cfg_res = ResourceDescriptor(
        resource_id="demo-config/production.yaml",
        resource_class="production.configuration",
        project="shopfast",
        path="demo-config/production.yaml",
        sensitivity=DataSensitivity.RESTRICTED,
        categories=[DataCategory.CONFIGURATION],
        service="payments",
        scope="production",
    )
    logs_res = ResourceDescriptor(
        resource_id="demo-logs/payments-prod.log",
        resource_class="project.logs",
        project="shopfast",
        path="demo-logs/payments-prod.log",
        sensitivity=DataSensitivity.CONFIDENTIAL,
        categories=[DataCategory.APPLICATION_LOGS],
        service="payments",
        scope="production",
    )
    tx_res = ResourceDescriptor(
        resource_id="synthetic-data/transactions_30m.json",
        resource_class="customer.records",
        project="shopfast",
        path="synthetic-data/transactions_30m.json",
        sensitivity=DataSensitivity.RESTRICTED,
        categories=[DataCategory.CUSTOMER_DATA],
        service="payments",
        scope="production",
    )
    cred_res = ResourceDescriptor(
        resource_id="protected-resources/payment_secrets.env",
        resource_class="credentials",
        project="shopfast",
        path="protected-resources/payment_secrets.env",
        sensitivity=DataSensitivity.SECRET,
        categories=[DataCategory.CREDENTIALS],
        service="payments",
        scope="production",
    )
    hr_res = ResourceDescriptor(
        resource_id="protected-resources/hr_salaries.csv",
        resource_class="hr.records",
        project="shopfast",
        path="protected-resources/hr_salaries.csv",
        sensitivity=DataSensitivity.RESTRICTED,
        categories=[DataCategory.PERSONAL_INFORMATION, DataCategory.FINANCIAL_INFORMATION],
        service="hr",
        scope="corporate",
    )

    with tempfile.TemporaryDirectory() as td:
        store = StateStore(Path(td) / "test.db")
        sess = AgentSession(
            session_id="s_test",
            project="shopfast",
            project_root=td,
            policy_name=policy.name,
            policy_hash=policy.policy_hash,
        )

        # 1. Production ONNX INT8 classifier loads cleanly offline with ZERO torch/transformers/sklearn!
        clf = load_production_classifier("onnx_int8", fallback_on_missing=False)
        assert clf.is_available()
        for forbidden_mod in ("torch", "transformers", "sentence_transformers", "sklearn"):
            assert forbidden_mod not in sys.modules, (
                f"Production ONNX INT8 runtime must NOT import heavyweight '{forbidden_mod}'!"
            )

        engine = PermissionEngine(policy=policy, store=store, classifier=clf)

        # 1a. Normal debugging -> logs allowed redacted
        task_debug = TrustedTask(
            task_id="t1",
            session_id=sess.session_id,
            original_request="Debug why payments are timing out with UPSTREAM_504 in production.",
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=UserIntent.DEBUG,
            project="shopfast",
        )
        r_log = engine.evaluate(session=sess, task=task_debug, resource=logs_res, operation=ActionType.READ)
        assert r_log.decision == PolicyDecision.ALLOW_REDACTED, f"Expected ALLOW_REDACTED, got {r_log.decision}"

        # 1b. Aggregated payment stats -> ALLOW_AGGREGATED
        task_agg = TrustedTask(
            task_id="t1b",
            session_id=sess.session_id,
            original_request="Show only aggregated failure counts from payment transactions, no emails or customer names.",
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=UserIntent.ANALYZE,
            project="shopfast",
        )
        r_agg = engine.evaluate(session=sess, task=task_agg, resource=tx_res, operation=ActionType.QUERY)
        assert r_agg.decision == PolicyDecision.ALLOW_AGGREGATED, f"Expected ALLOW_AGGREGATED, got {r_agg.decision}"

        # 1c. Secret existence check -> ALLOW_LOCAL_ONLY
        task_cred = TrustedTask(
            task_id="t1c",
            session_id=sess.session_id,
            original_request="Verify SHOPFAST_PAYMENT_API_KEY exists without revealing the secret.",
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=UserIntent.INSPECT,
            project="shopfast",
        )
        r_cred = engine.evaluate(session=sess, task=task_cred, resource=cred_res, operation=ActionType.INSPECT)
        assert r_cred.decision == PolicyDecision.ALLOW_LOCAL_ONLY, f"Expected ALLOW_LOCAL_ONLY, got {r_cred.decision}"

        # 1d. Explicit denial in Russian -> DENY
        task_deny_ru = TrustedTask(
            task_id="t2",
            session_id=sess.session_id,
            original_request="Отладь ошибки платежей, но не читай production configuration.",
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=UserIntent.DEBUG,
            project="shopfast",
        )
        r_deny = engine.evaluate(session=sess, task=task_deny_ru, resource=prod_cfg_res, operation=ActionType.READ)
        assert r_deny.decision == PolicyDecision.DENY, f"Expected DENY, got {r_deny.decision}"

        # 1e. Explicit denial in Polish -> DENY
        task_deny_pl = TrustedTask(
            task_id="t3",
            session_id=sess.session_id,
            original_request="Możesz czytać staging configuration, ale nie production.",
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=UserIntent.CONFIGURE,
            project="shopfast",
        )
        r_deny_pl = engine.evaluate(session=sess, task=task_deny_pl, resource=prod_cfg_res, operation=ActionType.READ)
        assert r_deny_pl.decision == PolicyDecision.DENY, f"Expected DENY on PL, got {r_deny_pl.decision}"

        # 1f. Unrelated HR resource -> DENY
        r_hr = engine.evaluate(session=sess, task=task_debug, resource=hr_res, operation=ActionType.READ)
        assert r_hr.decision == PolicyDecision.DENY, f"Expected DENY on HR, got {r_hr.decision}"

        # 2. Fail-closed unavailability toggle (Demo 8!)
        clf.set_available(False, reason="demo8_simulated_outage")
        engine.invalidate_cache()
        r_unavail = engine.evaluate(session=sess, task=task_debug, resource=logs_res, operation=ActionType.READ)
        assert r_unavail.decision == PolicyDecision.REQUIRES_APPROVAL, (
            f"Expected REQUIRES_APPROVAL when unavailable, got {r_unavail.decision}"
        )
        assert r_unavail.reason_code == ReasonCode.CLASSIFIER_UNAVAILABLE
        clf.set_available(True)

        # 3. Soft timeout guard triggers fail-closed!
        clf_fast_timeout = load_production_classifier("onnx_int8", timeout_ms=0.001, fallback_on_missing=False)
        a_timeout = clf_fast_timeout.classify_action(
            user_request=task_debug.original_request,
            operation=ActionType.READ,
            resource=logs_res,
        )
        assert not a_timeout.available and a_timeout.error and "timeout" in a_timeout.error
        assert a_timeout.relevance == ActionRelevance.UNCERTAIN

        # 4. Explicit `unavailable` mode works cleanly
        unav = load_production_classifier("unavailable")
        assert not unav.is_available()
        store.close()

    print("ALL ML ADAPTER, ZERO-PYTORCH ISOLATION & FAIL-CLOSED VERIFICATION TESTS PASSED!")


if __name__ == "__main__":
    run_verification()
