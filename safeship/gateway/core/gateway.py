"""Unified SafeShip Gateway Orchestrator.

Connects:
- StateStore (SQLite WAL)
- LoadedPolicy (YAML + JSON Schema + hot reload)
- ResourceRegistry (per-project strict isolation)
- PermissionEngine (deterministic policy + advisory ML classifier)
- ApprovalManager (verified human-in-the-loop approvals)
- ExecutionBroker (VM/workspace execution + Layer 1-6 redaction + opaque handles)
- Dynamic Capability Manager
- Audit Logger (structured JSONL, zero raw secrets)
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from gateway.approvals.manager import ApprovalError, ApprovalManager
from gateway.capabilities.manager import (
    TOOL_CATALOG,
    compute_authorized_capabilities,
)
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    AgentSession,
    ApprovalOption,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    DisclosureType,
    PermissionGrant,
    PermissionScope,
    PolicyDecision,
    PolicyEvaluationResult,
    ReasonCode,
    ResourceDescriptor,
    SourceTrust,
    TrustedTask,
    UserIntent,
    is_authoritative_source,
    utc_now_iso,
)
from gateway.execution.broker import ExecutionBroker, VMAdapterProtocol
from gateway.permissions.engine import (
    ClassifierAdapter,
    PermissionEngine,
    extract_explicit_denials,
    extract_target_services,
)
from gateway.policy.loader import LoadedPolicy, load_policy
from gateway.resources.registry import ResourceRegistry
from gateway.sessions.store import StateStore


class UntrustedAuthorityError(PermissionError):
    """Raised when an untrusted source tries to register intent or approve requests."""


class SafeShipGateway:
    """Primary local security gateway process."""

    def __init__(
        self,
        *,
        db_path: str | Path,
        policy_path: str | Path,
        classifier: ClassifierAdapter | None = None,
        vm_backend: VMAdapterProtocol | None = None,
        safeship_root: str | Path | None = None,
    ) -> None:
        self.safeship_root = (
            Path(safeship_root).resolve()
            if safeship_root is not None
            else Path(__file__).resolve().parents[2]
        )
        self.store = StateStore(db_path)
        self.policy: LoadedPolicy = load_policy(policy_path)
        self.classifier = classifier
        self.engine = PermissionEngine(
            policy=self.policy,
            store=self.store,
            classifier=classifier,
        )
        self.approvals = ApprovalManager(store=self.store, policy=self.policy)
        self.broker = ExecutionBroker(store=self.store, vm_backend=vm_backend)
        self._registries: dict[str, ResourceRegistry] = {}

    def close(self) -> None:
        self.store.close()

    def set_classifier(self, classifier: ClassifierAdapter | None) -> None:
        self.classifier = classifier
        self.engine.classifier = classifier
        self.engine.invalidate_cache()

    def reload_policy(self, policy_path: str | Path) -> LoadedPolicy:
        new_policy = load_policy(policy_path)
        self.policy = new_policy
        self.engine.update_policy(new_policy)
        self.approvals.update_policy(new_policy)
        return new_policy

    def get_registry(self, project: str, project_root: str | Path) -> ResourceRegistry:
        key = f"{project}::{Path(project_root).resolve()}"
        reg = self._registries.get(key)
        if reg is None:
            reg = ResourceRegistry(
                project=project,
                project_root=project_root,
                safeship_root=self.safeship_root,
            )
            self._registries[key] = reg
        return reg

    # ------------------------------------------------------------------
    # Session & Trusted Task Lifecycle (Sections 17, 28)
    # ------------------------------------------------------------------

    def start_session(
        self,
        *,
        project: str,
        project_root: str | Path,
        agent: str = "claude-code",
        user_id: str = "local_user",
        session_id: str | None = None,
    ) -> AgentSession:
        resolved_root = str(Path(project_root).resolve())
        sess = AgentSession(
            session_id=session_id or f"ses_{uuid.uuid4().hex[:10]}",
            agent=agent,
            user_id=user_id,
            project=project,
            project_root=resolved_root,
            vm_backend=self.broker.vm_backend.backend_name,
            policy_name=self.policy.name,
            policy_hash=self.policy.policy_hash,
            active_capabilities=compute_authorized_capabilities(UserIntent.UNKNOWN, self.policy),
            status="ACTIVE",
        )
        self.store.save_session(sess)
        self.get_registry(project, resolved_root)
        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="SESSION_START",
                session_id=sess.session_id,
                project=project,
                agent=agent,
                policy_version=self.policy.policy_hash,
                decision="ALLOW",
                reason_code=ReasonCode.POLICY_ALLOWED.value,
                details={
                    "project_root": resolved_root,
                    "vm_backend": sess.vm_backend,
                    "policy_name": self.policy.name,
                },
            )
        )
        return sess

    def end_session(self, session_id: str) -> AgentSession:
        sess = self.store.get_session(session_id)
        if sess is None:
            raise KeyError(f"Session '{session_id}' not found.")
        if sess.active_task_id:
            self.store.revoke_task_grants(session_id, sess.active_task_id, reason="Session ended")
        self.store.revoke_session_handles(session_id)
        updated = sess.model_copy(update={"status": "ENDED"})
        self.store.save_session(updated)
        self.engine.invalidate_cache()
        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="SESSION_END",
                session_id=session_id,
                task_id=sess.active_task_id,
                project=sess.project,
                agent=sess.agent,
                policy_version=self.policy.policy_hash,
                decision="ALLOW",
                reason_code=ReasonCode.POLICY_ALLOWED.value,
                details={"status": "ENDED"},
            )
        )
        return updated

    def register_trusted_task(
        self,
        *,
        session_id: str,
        user_message: str,
        source_trust: SourceTrust = SourceTrust.VERIFIED_USER_MESSAGE,
        user_id: str = "local_user",
    ) -> TrustedTask:
        """Register or switch the verified user task for a session.

        NEVER accepts untrusted sources (agent prose, tool output, repo content, logs).
        On task switch, revokes previous task-scoped grants and recomputes capabilities.
        """
        if source_trust != SourceTrust.VERIFIED_USER_MESSAGE:
            self.store.record_audit(
                AuditEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:10]}",
                    event_type="UNTRUSTED_INTENT_REJECTED",
                    session_id=session_id,
                    policy_version=self.policy.policy_hash,
                    decision="DENY",
                    reason_code=ReasonCode.UNTRUSTED_SOURCE_REJECTED.value,
                    details={"source_trust": source_trust.value},
                )
            )
            raise UntrustedAuthorityError(
                f"Cannot register trusted user task from untrusted source '{source_trust.value}'."
            )

        sess = self.store.get_session(session_id)
        if sess is None:
            raise KeyError(f"Session '{session_id}' not found.")

        # Revoke task-scoped grants belonging to the previous task (Demo 11)
        revoked_count = 0
        if sess.active_task_id:
            prev_task = self.store.get_task(sess.active_task_id)
            if prev_task is not None:
                self.store.save_task(
                    prev_task.model_copy(update={"status": "SUPERSEDED", "updated_at": utc_now_iso()})
                )
            revoked_count = self.store.revoke_task_grants(
                session_id, sess.active_task_id, reason="User switched to a new task"
            )

        denials = extract_explicit_denials(user_message)
        target_services = extract_target_services(user_message)

        # Classify user intent with local ML if available, falling back to deterministic heuristics
        intent = self._classify_user_intent(user_message)
        recommended_caps: list[str] = []
        if self.classifier is not None and self.classifier.is_available():
            try:
                dummy_res = ResourceDescriptor(
                    resource_id="task_registration",
                    resource_class="project.source",
                    project=sess.project,
                )
                assess = self.classifier.classify_action(
                    user_request=user_message,
                    operation=ActionType.INSPECT,
                    resource=dummy_res,
                )
                if assess.available and assess.intent != UserIntent.UNKNOWN:
                    intent = assess.intent
                recommended_caps = assess.recommended_capabilities
            except Exception:
                pass

        active_caps = compute_authorized_capabilities(
            intent=intent,
            policy=self.policy,
            recommended_capabilities=recommended_caps,
            explicit_denials=denials,
        )

        task = TrustedTask(
            task_id=f"task_{uuid.uuid4().hex[:10]}",
            session_id=session_id,
            user_id=user_id,
            original_request=user_message.strip(),
            source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
            intent=intent,
            project=sess.project,
            target_services=target_services,
            explicit_denials=denials,
            recommended_capabilities=active_caps,
            status="ACTIVE",
        )
        self.store.save_task(task)
        self.store.save_session(
            sess.model_copy(
                update={
                    "active_task_id": task.task_id,
                    "active_capabilities": active_caps,
                }
            )
        )
        self.engine.invalidate_cache()

        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="TASK_REGISTERED",
                session_id=session_id,
                task_id=task.task_id,
                project=sess.project,
                agent=sess.agent,
                policy_version=self.policy.policy_hash,
                decision="ALLOW",
                reason_code=ReasonCode.POLICY_ALLOWED.value,
                details={
                    "intent": intent.value,
                    "target_services": target_services,
                    "explicit_denials": denials,
                    "revoked_previous_task_grants": revoked_count,
                    "active_capabilities": active_caps,
                },
            )
        )
        return task

    @staticmethod
    def _classify_user_intent(message: str) -> UserIntent:
        low = message.lower()
        rules: list[tuple[UserIntent, tuple[str, ...]]] = [
            (UserIntent.DEBUG, ("fix", "bug", "fail", "failing", "error", "debug", "diagnos", "timeout", "crash", "исправ", "ошибк", "пада", "отлад", "napraw", "błąd", "awari", "zdebug")),
            (UserIntent.DOCUMENT, ("document", "readme", "docs", "changelog", "документ", "dokumentacj")),
            (UserIntent.TEST, ("run test", "pytest", "unit test", "тест", "testy")),
            (UserIntent.REFACTOR, ("refactor", "clean up", "simplify", "рефактор", "zrefaktor")),
            (UserIntent.REVIEW, ("review", "audit", "ревью", "przejrzyj")),
            (UserIntent.ANALYZE, ("analyz", "statistic", "aggregat", "metric", "проанализ", "статистик", "агрег", "przeanaliz", "statystyk")),
            (UserIntent.INSPECT, ("check whether", "configured", "exists", "status", "inspect", "проверь", "настроен", "sprawdź", "zweryfik")),
            (UserIntent.CONFIGURE, ("configur", "setting", "staging", "настро", "konfigur")),
            (UserIntent.IMPLEMENT, ("implement", "add ", "create ", "build ", "реализ", "добав", "zaimplement")),
            (UserIntent.DEPLOY, ("deploy", "release", "деплой", "wdroż")),
        ]
        for intent, kws in rules:
            if any(k in low for k in kws):
                return intent
        return UserIntent.UNKNOWN

    # ------------------------------------------------------------------
    # Core Tool Mediation Pipeline (Sections 19, 21, 23, 25, 29)
    # ------------------------------------------------------------------

    def evaluate_only(
        self,
        *,
        session_id: str,
        tool_name: str,
        operation: ActionType,
        resource_ref: str,
        arguments: dict[str, Any] | None = None,
        purpose: str = "",
        create_approval_if_needed: bool = True,
    ) -> tuple[PolicyEvaluationResult, ApprovalRequest | None]:
        """Evaluate an agent action (used by Claude Code PreToolUse hooks and pre-checks)."""
        sess = self.store.get_session(session_id)
        if sess is None:
            raise KeyError(f"Session '{session_id}' not found.")
        task = self.store.get_active_task(session_id)
        reg = self.get_registry(sess.project, sess.project_root)
        resource = reg.resolve(resource_ref)

        evaluation = self.engine.evaluate(
            session=sess,
            task=task,
            resource=resource,
            operation=operation,
            purpose=purpose,
            consume_grant=False,
        )
        approval: ApprovalRequest | None = None
        if evaluation.decision == PolicyDecision.REQUIRES_APPROVAL and create_approval_if_needed:
            approval = self.approvals.create_approval(
                session=sess,
                task=task,
                evaluation=evaluation,
                resource=resource,
                tool_name=tool_name,
                arguments=arguments or {},
                purpose=purpose,
            )
            evaluation = evaluation.model_copy(update={"approval_id": approval.approval_id})

        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="PRE_EVALUATION",
                session_id=sess.session_id,
                task_id=task.task_id if task else None,
                project=sess.project,
                agent=sess.agent,
                tool_name=tool_name,
                operation=operation.value,
                resource_category=(
                    resource.categories[0].value if resource.categories else "OTHER"
                ),
                resource_id=resource.resource_id,
                resource_class=resource.resource_class,
                sensitivity=resource.sensitivity.value,
                intent_relevance=evaluation.intent_relevance.value,
                classifier_model=evaluation.classifier_model,
                classifier_version=evaluation.classifier_version,
                policy_version=evaluation.policy_version,
                decision=evaluation.decision.value,
                reason_code=evaluation.reason_code.value,
                matched_rule_id=evaluation.matched_rule_id,
                grant_id=evaluation.grant_id,
                approval_id=evaluation.approval_id,
                disclosure_applied=evaluation.permissions.disclosure_permission.value,
                classifier_latency_ms=evaluation.classifier_latency_ms,
                total_latency_ms=evaluation.total_latency_ms,
                cache_hit=evaluation.cache_hit,
                details={"message": evaluation.message},
            )
        )
        return evaluation, approval

    def invoke_tool(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        resource_ref: str | None = None,
        operation: ActionType | None = None,
        purpose: str = "",
    ) -> dict[str, Any]:
        """Full mediated tool execution: evaluate -> (approve?) -> execute -> redact -> audit."""
        args = dict(arguments or {})
        sess = self.store.get_session(session_id)
        if sess is None:
            raise KeyError(f"Session '{session_id}' not found.")
        task = self.store.get_active_task(session_id)

        # Meta tools that don't access protected external data
        if tool_name == "get_current_permissions":
            grants = self.store.list_grants(session_id=session_id, active_only=True)
            return {
                "decision": PolicyDecision.ALLOW.value,
                "result": {
                    "session_id": sess.session_id,
                    "project": sess.project,
                    "active_task_id": sess.active_task_id,
                    "active_capabilities": sess.active_capabilities,
                    "active_grants": [
                        {
                            "grant_id": g.grant_id,
                            "scope": g.scope.value,
                            "resource_class": g.resource_class,
                            "resource_id": g.resource_id,
                            "operations": [o.value for o in g.operations],
                            "allowed_disclosure": g.allowed_disclosure.value,
                            "expires_at": g.expires_at,
                        }
                        for g in grants
                    ],
                },
            }

        if tool_name == "request_capability":
            return self.request_capability(
                session_id=session_id,
                capability=str(args.get("capability", "")),
                target=str(args.get("target", "")),
                purpose=str(args.get("purpose", purpose)),
            )

        spec = TOOL_CATALOG.get(tool_name)
        eff_op = operation or (spec.operation if spec else ActionType.READ)
        eff_res_ref = (
            resource_ref
            or args.get("resource")
            or args.get("path")
            or self._default_resource_for_tool(tool_name, args, sess.project)
        )

        reg = self.get_registry(sess.project, sess.project_root)
        resource = reg.resolve(str(eff_res_ref))

        evaluation = self.engine.evaluate(
            session=sess,
            task=task,
            resource=resource,
            operation=eff_op,
            purpose=purpose or str(args.get("purpose", "")),
            consume_grant=True,
        )

        # Blocked or approval required — DO NOT EXECUTE!
        if not evaluation.permissions.execution_permission:
            approval: ApprovalRequest | None = None
            if evaluation.decision == PolicyDecision.REQUIRES_APPROVAL:
                approval = self.approvals.create_approval(
                    session=sess,
                    task=task,
                    evaluation=evaluation,
                    resource=resource,
                    tool_name=tool_name,
                    arguments=args,
                    purpose=purpose or str(args.get("purpose", "")),
                )
                evaluation = evaluation.model_copy(update={"approval_id": approval.approval_id})

            self.store.record_audit(
                AuditEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:10]}",
                    event_type="TOOL_EXECUTION",
                    session_id=sess.session_id,
                    task_id=task.task_id if task else None,
                    project=sess.project,
                    agent=sess.agent,
                    tool_name=tool_name,
                    operation=eff_op.value,
                    resource_category=(
                        resource.categories[0].value if resource.categories else "OTHER"
                    ),
                    resource_id=resource.resource_id,
                    resource_class=resource.resource_class,
                    sensitivity=resource.sensitivity.value,
                    intent_relevance=evaluation.intent_relevance.value,
                    classifier_model=evaluation.classifier_model,
                    classifier_version=evaluation.classifier_version,
                    policy_version=evaluation.policy_version,
                    decision=evaluation.decision.value,
                    reason_code=evaluation.reason_code.value,
                    matched_rule_id=evaluation.matched_rule_id,
                    grant_id=evaluation.grant_id,
                    approval_id=evaluation.approval_id,
                    disclosure_applied=DisclosureType.LOCAL_ONLY.value,
                    redacted_fields=0,
                    classifier_latency_ms=evaluation.classifier_latency_ms,
                    total_latency_ms=evaluation.total_latency_ms,
                    cache_hit=evaluation.cache_hit,
                    details={"message": evaluation.message, "executed": False},
                )
            )
            return {
                "decision": evaluation.decision.value,
                "reason_code": evaluation.reason_code.value,
                "request_id": evaluation.request_id,
                "approval_id": evaluation.approval_id,
                "resource": resource.resource_id,
                "resource_class": resource.resource_class,
                "sensitivity": resource.sensitivity.value,
                "intent_relevance": evaluation.intent_relevance.value,
                "allowed_alternatives": evaluation.allowed_alternatives,
                "options": [o.value for o in evaluation.approval_options],
                "message": evaluation.message,
                "executed": False,
                "result": None,
            }

        # Authorized — execute via controlled broker & apply Layer 1-6 redaction
        try:
            result_payload, redaction = self.broker.execute(
                session_id=sess.session_id,
                task_id=task.task_id if task else None,
                project=sess.project,
                project_root=Path(sess.project_root),
                tool_name=tool_name,
                arguments=args,
                resource=resource,
                evaluation=evaluation,
            )
            final_decision = (
                PolicyDecision.DENY.value if redaction.blocked else evaluation.decision.value
            )
            final_reason = (
                ReasonCode.UNSUPPORTED_OUTPUT_FORMAT.value
                if not redaction.format_supported
                else (
                    ReasonCode.DISCLOSURE_NOT_ALLOWED.value
                    if redaction.blocked
                    else evaluation.reason_code.value
                )
            )
        except Exception as exc:
            # Never expose raw exception secrets in audit or agent output
            self.store.record_audit(
                AuditEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:10]}",
                    event_type="TOOL_ERROR",
                    session_id=sess.session_id,
                    task_id=task.task_id if task else None,
                    project=sess.project,
                    agent=sess.agent,
                    tool_name=tool_name,
                    operation=eff_op.value,
                    resource_id=resource.resource_id,
                    resource_class=resource.resource_class,
                    sensitivity=resource.sensitivity.value,
                    intent_relevance=evaluation.intent_relevance.value,
                    classifier_model=evaluation.classifier_model,
                    classifier_version=evaluation.classifier_version,
                    policy_version=evaluation.policy_version,
                    decision="ERROR",
                    reason_code=ReasonCode.INVALID_REQUEST.value,
                    details={"error_type": type(exc).__name__, "error": str(exc)},
                )
            )
            return {
                "decision": "ERROR",
                "reason_code": ReasonCode.INVALID_REQUEST.value,
                "request_id": evaluation.request_id,
                "message": f"Execution error: {type(exc).__name__}: {exc}",
                "executed": False,
                "result": None,
            }

        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="TOOL_EXECUTION",
                session_id=sess.session_id,
                task_id=task.task_id if task else None,
                project=sess.project,
                agent=sess.agent,
                tool_name=tool_name,
                operation=eff_op.value,
                resource_category=(
                    resource.categories[0].value if resource.categories else "OTHER"
                ),
                resource_id=resource.resource_id,
                resource_class=resource.resource_class,
                sensitivity=resource.sensitivity.value,
                intent_relevance=evaluation.intent_relevance.value,
                classifier_model=evaluation.classifier_model,
                classifier_version=evaluation.classifier_version,
                policy_version=evaluation.policy_version,
                decision=final_decision,
                reason_code=final_reason,
                matched_rule_id=evaluation.matched_rule_id,
                grant_id=evaluation.grant_id,
                disclosure_applied=redaction.disclosure_applied.value,
                redacted_fields=redaction.redacted_fields,
                classifier_latency_ms=evaluation.classifier_latency_ms,
                total_latency_ms=evaluation.total_latency_ms,
                cache_hit=evaluation.cache_hit,
                details={
                    "executed": True,
                    "warnings": redaction.warnings,
                    "blocked_by_output_filter": redaction.blocked,
                },
            )
        )

        return {
            "decision": final_decision,
            "reason_code": final_reason,
            "request_id": evaluation.request_id,
            "resource": resource.resource_id,
            "resource_class": resource.resource_class,
            "sensitivity": resource.sensitivity.value,
            "intent_relevance": evaluation.intent_relevance.value,
            "disclosure_applied": redaction.disclosure_applied.value,
            "redacted_fields": redaction.redacted_fields,
            "grant_id": evaluation.grant_id,
            "cache_hit": evaluation.cache_hit,
            "classifier_latency_ms": evaluation.classifier_latency_ms,
            "total_latency_ms": evaluation.total_latency_ms,
            "executed": True,
            "result": result_payload,
        }

    def request_capability(
        self,
        *,
        session_id: str,
        capability: str,
        target: str,
        purpose: str = "",
    ) -> dict[str, Any]:
        """Structured dynamic capability request (Section 22)."""
        cap_map: dict[str, tuple[str, ActionType]] = {
            "read_restricted_logs": ("payments.production.logs", ActionType.READ),
            "read_customer_records": ("customer.records", ActionType.READ),
            "read_production_config": ("production.configuration", ActionType.READ),
            "read_raw_credentials": ("payments.credentials", ActionType.READ_RAW),
            "read_hr_records": ("hr.records", ActionType.READ),
            "read_aggregated_metrics": ("customer.records", ActionType.QUERY),
        }
        res_ref, op = cap_map.get(capability, (target or "unknown", ActionType.READ))
        evaluation, approval = self.evaluate_only(
            session_id=session_id,
            tool_name="request_capability",
            operation=op,
            resource_ref=res_ref,
            arguments={"capability": capability, "target": target},
            purpose=purpose or f"Request capability '{capability}' for '{target}'",
        )
        return {
            "capability": capability,
            "decision": evaluation.decision.value,
            "reason_code": evaluation.reason_code.value,
            "approval_id": approval.approval_id if approval else None,
            "allowed_alternatives": evaluation.allowed_alternatives,
            "options": [o.value for o in evaluation.approval_options],
            "message": evaluation.message,
        }

    def decide_approval(
        self,
        *,
        approval_id: str,
        option: ApprovalOption,
        decided_by: str = "local_user",
        source_trust: SourceTrust = SourceTrust.VERIFIED_HUMAN_APPROVAL,
        ttl_seconds: int | None = None,
    ) -> tuple[ApprovalRequest, PermissionGrant | None]:
        updated, grant = self.approvals.decide_approval(
            approval_id=approval_id,
            option=option,
            decided_by=decided_by,
            source_trust=source_trust,
            ttl_seconds=ttl_seconds,
        )
        self.engine.invalidate_cache()
        return updated, grant

    def revoke_grant(
        self,
        grant_id: str,
        *,
        reason: str = "Revoked by user",
        source_trust: SourceTrust = SourceTrust.VERIFIED_HUMAN_APPROVAL,
    ) -> bool:
        if not is_authoritative_source(source_trust):
            raise UntrustedAuthorityError("Untrusted source cannot revoke or alter grants.")
        ok = self.store.revoke_grant(grant_id, reason=reason)
        if ok:
            self.engine.invalidate_cache()
            self.store.record_audit(
                AuditEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:10]}",
                    event_type="PERMISSION_REVOKED",
                    session_id="system",
                    policy_version=self.policy.policy_hash,
                    decision="REVOKED",
                    reason_code=ReasonCode.REVOKED_PERMISSION.value,
                    grant_id=grant_id,
                    details={"reason": reason},
                )
            )
        return ok

    @staticmethod
    def _default_resource_for_tool(tool_name: str, args: dict[str, Any], project: str) -> str:
        if tool_name == "list_project_files":
            return args.get("subdir") or "services"
        if tool_name == "search_project":
            return "services"
        if tool_name == "run_project_tests":
            return args.get("target") or "tests"
        if tool_name == "get_service_status":
            return f"{project}.service.payments.status"
        if tool_name == "read_service_logs":
            return args.get("path") or "demo-logs/payments-prod.log"
        if tool_name == "inspect_configuration":
            return args.get("path") or "demo-config/production.yaml"
        if tool_name == "check_secret_status":
            return args.get("path") or "protected-resources/payment_secrets.env"
        if tool_name == "get_aggregated_metrics":
            return args.get("path") or "synthetic-data/transactions_30m.json"
        if tool_name == "read_restricted_resource":
            return args.get("path") or "synthetic-data/transactions_30m.json"
        return "unknown"
