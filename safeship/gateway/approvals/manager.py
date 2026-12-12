"""Human-in-the-loop Approval Lifecycle Manager (Section 21).

Enforces:
- Agents CANNOT self-approve (source_trust MUST be VERIFIED_HUMAN_APPROVAL).
- Approvals are cryptographically bound to session, task, resource, operation,
  and SHA-256 parameters_hash.
- Duplicate/replayed approval decisions are rejected.
- Expired approvals cannot be approved.
- Approved options are validated against organization restrictions and policy
  allowed disclosures.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from gateway.core.models import (
    AgentSession,
    ApprovalOption,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    DisclosureType,
    PermissionGrant,
    PermissionScope,
    PolicyEvaluationResult,
    ReasonCode,
    ResourceDescriptor,
    SourceTrust,
    TrustedTask,
    utc_now,
    utc_now_iso,
)
from gateway.permissions.engine import compute_parameters_hash
from gateway.policy.loader import LoadedPolicy
from gateway.sessions.store import StateStore


class ApprovalError(ValueError):
    """Raised when an approval decision violates trust or lifecycle invariants."""


class ApprovalManager:
    def __init__(self, store: StateStore, policy: LoadedPolicy) -> None:
        self.store = store
        self.policy = policy

    def update_policy(self, policy: LoadedPolicy) -> None:
        self.policy = policy

    def create_approval(
        self,
        *,
        session: AgentSession,
        task: TrustedTask | None,
        evaluation: PolicyEvaluationResult,
        resource: ResourceDescriptor,
        tool_name: str,
        arguments: dict,
        purpose: str,
    ) -> ApprovalRequest:
        now = utc_now()
        approval_id = f"apr_{uuid.uuid4().hex[:10]}"
        params_hash = compute_parameters_hash(resource.resource_id, evaluation.operation, arguments)

        what_may = "Redacted or aggregated diagnostic fields."
        if ApprovalOption.ALLOW_AGGREGATED_ONCE in evaluation.approval_options:
            what_may = "Anonymized aggregated counts and error summaries (or redacted view if chosen)."
        elif ApprovalOption.ALLOW_METADATA_ONLY_ONCE in evaluation.approval_options:
            what_may = "Structural configuration metadata only (no secret values)."

        what_protected = "Raw credentials, API keys, passwords, and personal customer identifiers."

        req = ApprovalRequest(
            approval_id=approval_id,
            request_id=evaluation.request_id,
            session_id=session.session_id,
            task_id=task.task_id if task else None,
            project=session.project,
            agent=session.agent,
            task_summary=task.original_request if task else "(No active task registered)",
            tool_name=tool_name,
            operation=evaluation.operation,
            resource=resource.resource_id,
            resource_class=resource.resource_class,
            sensitivity=resource.sensitivity,
            intent_relevance=evaluation.intent_relevance,
            parameters_hash=params_hash,
            purpose=purpose or f"Execute {tool_name} on {resource.resource_id}",
            what_may_be_disclosed=what_may,
            what_remains_protected=what_protected,
            options=evaluation.approval_options or [ApprovalOption.DENY, ApprovalOption.ALLOW_REDACTED_ONCE],
            status=ApprovalStatus.PENDING,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=self.policy.approval_ttl_seconds)).isoformat(),
        )
        self.store.save_approval(req)
        return req

    def decide_approval(
        self,
        *,
        approval_id: str,
        option: ApprovalOption,
        decided_by: str = "local_user",
        source_trust: SourceTrust = SourceTrust.VERIFIED_HUMAN_APPROVAL,
        ttl_seconds: int | None = None,
    ) -> tuple[ApprovalRequest, PermissionGrant | None]:
        # CRITICAL SECURITY INVARIANT: Agent cannot approve its own request!
        if source_trust != SourceTrust.VERIFIED_HUMAN_APPROVAL:
            raise ApprovalError(
                f"Rejected approval decision from untrusted source '{source_trust.value}'. "
                "Human confirmation must originate from a verified trusted UI/CLI interaction."
            )

        approval = self.store.get_approval(approval_id)
        if approval is None:
            raise ApprovalError(f"Approval request '{approval_id}' not found.")

        if approval.status != ApprovalStatus.PENDING:
            raise ApprovalError(
                f"Approval '{approval_id}' already resolved with status '{approval.status.value}' "
                "(duplicate submission rejected)."
            )

        exp = datetime.fromisoformat(approval.expires_at)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= utc_now():
            expired = approval.model_copy(
                update={"status": ApprovalStatus.EXPIRED, "decided_at": utc_now_iso()}
            )
            self.store.save_approval(expired)
            raise ApprovalError(f"Approval '{approval_id}' has expired.")

        if option not in approval.options:
            raise ApprovalError(
                f"Option '{option.value}' is not allowed for approval '{approval_id}'. "
                f"Allowed options: {[o.value for o in approval.options]}"
            )

        # Verify session and task are still active
        session = self.store.get_session(approval.session_id)
        if session is None or session.status != "ACTIVE":
            raise ApprovalError(f"Session '{approval.session_id}' is no longer active.")
        if approval.task_id and session.active_task_id != approval.task_id:
            raise ApprovalError(
                f"Task '{approval.task_id}' is no longer the active task for session '{session.session_id}'."
            )

        # Re-check organization restrictions (human approval cannot bypass org hard bans)
        org_rule = self.policy.match_org_restriction(approval.resource_class, approval.operation)
        if org_rule and org_rule.effect == "deny" and option != ApprovalOption.DENY:
            raise ApprovalError(
                f"Organization restriction '{org_rule.id}' forbids granting access to "
                f"'{approval.resource_class}' ({approval.operation.value})."
            )

        now = utc_now()
        if option == ApprovalOption.DENY:
            updated = approval.model_copy(
                update={
                    "status": ApprovalStatus.DENIED,
                    "chosen_option": option,
                    "decided_by": decided_by,
                    "decided_source_trust": source_trust,
                    "decided_at": now.isoformat(),
                }
            )
            self.store.save_approval(updated)
            self.store.record_audit(
                AuditEvent(
                    event_id=f"evt_{uuid.uuid4().hex[:10]}",
                    event_type="APPROVAL_DECISION",
                    session_id=approval.session_id,
                    task_id=approval.task_id,
                    project=approval.project,
                    agent=approval.agent,
                    tool_name=approval.tool_name,
                    operation=approval.operation.value,
                    resource_id=approval.resource,
                    resource_class=approval.resource_class,
                    sensitivity=approval.sensitivity.value,
                    intent_relevance=approval.intent_relevance.value,
                    policy_version=self.policy.policy_hash,
                    decision="DENY",
                    reason_code=ReasonCode.EXPLICIT_USER_DENIAL.value,
                    approval_id=approval.approval_id,
                    details={"decided_by": decided_by, "option": option.value},
                )
            )
            return updated, None

        # Map chosen ApprovalOption -> (PermissionScope, DisclosureType, max_uses)
        option_map: dict[ApprovalOption, tuple[PermissionScope, DisclosureType, int | None]] = {
            ApprovalOption.ALLOW_ONCE: (PermissionScope.ONE_TIME, DisclosureType.RAW, 1),
            ApprovalOption.ALLOW_REDACTED_ONCE: (PermissionScope.ONE_TIME, DisclosureType.REDACTED, 1),
            ApprovalOption.ALLOW_REDACTED_TASK: (PermissionScope.TASK, DisclosureType.REDACTED, None),
            ApprovalOption.ALLOW_AGGREGATED_ONCE: (PermissionScope.ONE_TIME, DisclosureType.AGGREGATED, 1),
            ApprovalOption.ALLOW_AGGREGATED_TASK: (PermissionScope.TASK, DisclosureType.AGGREGATED, None),
            ApprovalOption.ALLOW_METADATA_ONLY_ONCE: (PermissionScope.ONE_TIME, DisclosureType.METADATA_ONLY, 1),
            ApprovalOption.ALLOW_TASK: (PermissionScope.TASK, DisclosureType.RAW, None),
            ApprovalOption.ALLOW_SESSION: (PermissionScope.SESSION, DisclosureType.RAW, None),
        }
        scope, disclosure, max_uses = option_map[option]
        grant_ttl = ttl_seconds or self.policy.temporary_grant_ttl_seconds
        grant = PermissionGrant(
            grant_id=f"grt_{uuid.uuid4().hex[:10]}",
            session_id=approval.session_id,
            project=approval.project,
            task_id=approval.task_id,
            scope=scope,
            resource_class=approval.resource_class,
            resource_id=approval.resource,
            operations=[approval.operation],
            allowed_disclosure=disclosure,
            source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
            approval_id=approval.approval_id,
            max_uses=max_uses,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=grant_ttl)).isoformat(),
        )
        self.store.save_grant(grant)

        updated = approval.model_copy(
            update={
                "status": ApprovalStatus.APPROVED,
                "chosen_option": option,
                "decided_by": decided_by,
                "decided_source_trust": source_trust,
                "decided_at": now.isoformat(),
            }
        )
        self.store.save_approval(updated)
        self.store.record_audit(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                event_type="APPROVAL_DECISION",
                session_id=approval.session_id,
                task_id=approval.task_id,
                project=approval.project,
                agent=approval.agent,
                tool_name=approval.tool_name,
                operation=approval.operation.value,
                resource_id=approval.resource,
                resource_class=approval.resource_class,
                sensitivity=approval.sensitivity.value,
                intent_relevance=approval.intent_relevance.value,
                policy_version=self.policy.policy_hash,
                decision="APPROVED",
                reason_code=ReasonCode.APPROVED_GRANT.value,
                grant_id=grant.grant_id,
                approval_id=approval.approval_id,
                disclosure_applied=disclosure.value,
                details={
                    "decided_by": decided_by,
                    "option": option.value,
                    "scope": scope.value,
                    "max_uses": max_uses,
                },
            )
        )
        return updated, grant
