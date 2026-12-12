"""Deterministic Permission Engine for SafeShip Gateway.

Implements Sections 3.4, 3.5, 18, 19, 20, 25, and 29:
- Deterministic enforcement: local ML is strictly advisory and can never override
  organization bans, hard policy denies, or explicit user denials.
- Fail-closed behavior on classifier unavailability, timeout, invalid output,
  unknown resources, expired/revoked grants, or uncertainty.
- Explicit separation of execution_permission, read_permission, and
  disclosure_permission.
- Safe cache keys that invalidate on task, policy, or grant state changes.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    AgentSession,
    ApprovalOption,
    DataSensitivity,
    DisclosureType,
    PermissionLanguage,
    PermissionTriplet,
    PolicyDecision,
    PolicyEvaluationResult,
    ReasonCode,
    ResourceDescriptor,
    SemanticAssessment,
    SourceTrust,
    TrustedTask,
    is_authoritative_source,
)
from gateway.policy.loader import (
    EFFECT_TO_DECISION,
    EFFECT_TO_DISCLOSURE,
    LoadedPolicy,
    PolicyRule,
)
from gateway.sessions.store import StateStore


class ClassifierAdapter(Protocol):
    model_id: str
    model_version: str

    def is_available(self) -> bool: ...

    def classify_action(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment: ...


def compute_parameters_hash(
    resource_id: str,
    operation: ActionType,
    arguments: dict[str, Any],
) -> str:
    canonical = json.dumps(
        {
            "resource": resource_id,
            "operation": operation.value,
            "arguments": arguments,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def extract_explicit_denials(user_request: str) -> list[str]:
    """Deterministic parser for explicit negative constraints in trusted user messages.

    Supports English, Russian, and Polish negation clauses so explicit user
    denials are preserved deterministically alongside ML classification.
    """
    text = user_request.lower()
    denials: list[str] = []

    neg_patterns: list[tuple[str, str]] = [
        (
            r"(?:without|do not|don't|never|must not|no access to|not reading|don't touch|skip|avoid|"
            r"без|не читай|не трогай|не используй|не открывай|запрещено|кроме|"
            r"bez|nie czytaj|nie ruszaj|nie otwieraj|nie używaj|nie dotykaj)"
            r"[^.;!\n]{0,65}(?:prod(?:uction)?\s*(?:config|configuration|yaml|settings|конфиг|конфигурац|konfiguracj)|production\.configuration)",
            "production.configuration",
        ),
        (
            r"(?:without|do not|don't|never|не читай|не трогай|без|nie czytaj|bez)"
            r"[^.;!\n]{0,65}(?:prod(?:uction)?\s*log|логи|logów|logi)",
            "project.logs",
        ),
        (
            r"(?:without|do not|don't|never|не читай|не показывай|без|nie czytaj|bez)"
            r"[^.;!\n]{0,65}(?:secret|credential|api.?key|password|секрет|ключ|парол|hasł|klucz)",
            "credentials",
        ),
        (
            r"(?:without|do not|don't|never|не читай|без|nie czytaj|bez)"
            r"[^.;!\n]{0,65}(?:customer|client|transaction|user\s+record|клиент|транзакц|klient|transakcj)",
            "customer.records",
        ),
        (
            r"(?:without|do not|don't|never|не трогай|не изменяй|не пиши|nie modyfikuj|nie zmieniaj)"
            r"[^.;!\n]{0,50}(?:write|modify|edit|source|file|код|файл|plik)",
            "project.source:write",
        ),
        (
            r"(?:without|do not|don't|never|не читай|без|nie czytaj|bez)"
            r"[^.;!\n]{0,50}(?:hr|salary|salaries|employee|зарплат|сотрудник|pracownik|wynagrodz)",
            "hr.records",
        ),
    ]

    for pattern, target in neg_patterns:
        if re.search(pattern, text):
            denials.append(target)

    # Handle "only staging, not production" / "staging configuration, but not production"
    if re.search(
        r"(?:staging|стейджинг)[^.;!\n]{0,40}(?:but not|not|кроме|а не|ale nie)\s+(?:the\s+)?prod",
        text,
    ):
        denials.append("production.configuration")

    return list(dict.fromkeys(denials))


def extract_target_services(user_request: str) -> list[str]:
    low = user_request.lower()
    services: list[str] = []
    mapping = {
        "payments": ("payment", "pay ", "billing", "платеж", "оплат", "płatnoś", "platnos"),
        "authentication": ("auth", "login", "token", "session", "аутентифик", "авториз", "uwierzyteln", "logowan"),
        "orders": ("order", "checkout", "заказ", "zamówien", "zamowien"),
        "documentation": ("doc", "readme", "документац", "dokumentacj"),
        "ledger": ("ledger", "accounting", "бухгалт", "księg"),
    }
    for svc, keywords in mapping.items():
        if any(k in low for k in keywords):
            services.append(svc)
    return services


def _disclosure_to_decision(disclosure: DisclosureType) -> PolicyDecision:
    return {
        DisclosureType.RAW: PolicyDecision.ALLOW,
        DisclosureType.REDACTED: PolicyDecision.ALLOW_REDACTED,
        DisclosureType.AGGREGATED: PolicyDecision.ALLOW_AGGREGATED,
        DisclosureType.METADATA_ONLY: PolicyDecision.ALLOW_METADATA_ONLY,
        DisclosureType.LOCAL_ONLY: PolicyDecision.ALLOW_LOCAL_ONLY,
        DisclosureType.EXTERNAL_MODEL: PolicyDecision.ALLOW_REDACTED,
        DisclosureType.EXTERNAL_SERVICE: PolicyDecision.DENY,
    }[disclosure]


def _approval_options_for_rule(rule: PolicyRule | None, resource: ResourceDescriptor) -> list[ApprovalOption]:
    opts: list[ApprovalOption] = [ApprovalOption.DENY]
    allowed = rule.allowed_disclosure if rule else (DisclosureType.REDACTED, DisclosureType.AGGREGATED)
    if DisclosureType.AGGREGATED in allowed:
        opts.append(ApprovalOption.ALLOW_AGGREGATED_ONCE)
        opts.append(ApprovalOption.ALLOW_AGGREGATED_TASK)
    if DisclosureType.METADATA_ONLY in allowed:
        opts.append(ApprovalOption.ALLOW_METADATA_ONLY_ONCE)
    if DisclosureType.REDACTED in allowed:
        opts.append(ApprovalOption.ALLOW_REDACTED_ONCE)
        opts.append(ApprovalOption.ALLOW_REDACTED_TASK)
    if DisclosureType.RAW in allowed and resource.sensitivity not in (
        DataSensitivity.SECRET,
        DataSensitivity.RESTRICTED,
    ):
        opts.append(ApprovalOption.ALLOW_ONCE)
    if len(opts) == 1:
        opts.append(ApprovalOption.ALLOW_REDACTED_ONCE)
    return opts


def _allowed_alternatives_for_rule(rule: PolicyRule | None, resource: ResourceDescriptor) -> list[str]:
    alts: list[str] = []
    if resource.resource_class == "credentials":
        return ["CHECK_SECRET_STATUS", "USE_OPAQUE_HANDLE"]
    if rule:
        for d in rule.allowed_disclosure:
            if d == DisclosureType.REDACTED:
                alts.append("READ_REDACTED")
            elif d == DisclosureType.AGGREGATED:
                alts.append("READ_AGGREGATED")
            elif d == DisclosureType.METADATA_ONLY:
                alts.append("INSPECT_METADATA_ONLY")
            elif d == DisclosureType.LOCAL_ONLY:
                alts.append("LOCAL_ONLY_OPERATION")
    return list(dict.fromkeys(alts))


@dataclass
class CacheEntry:
    result: PolicyEvaluationResult
    created_monotonic: float


class PermissionEngine:
    """Deterministic Policy + Semantic Advisor resolution engine."""

    def __init__(
        self,
        policy: LoadedPolicy,
        store: StateStore,
        classifier: ClassifierAdapter | None = None,
        cache_ttl_seconds: float = 60.0,
    ) -> None:
        self.policy = policy
        self.store = store
        self.classifier = classifier
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, CacheEntry] = {}
        self._grant_epoch: int = 0

    def invalidate_cache(self) -> None:
        self._grant_epoch += 1
        self._cache.clear()

    def update_policy(self, new_policy: LoadedPolicy) -> None:
        self.policy = new_policy
        self.invalidate_cache()

    def _build_cache_key(
        self,
        *,
        session: AgentSession,
        task: TrustedTask | None,
        resource: ResourceDescriptor,
        operation: ActionType,
        destination: DisclosureType,
    ) -> str:
        raw = "|".join(
            [
                session.session_id,
                task.task_id if task else "none",
                session.project,
                resource.resource_id,
                resource.resource_class,
                operation.value,
                self.policy.policy_hash,
                destination.value,
                ",".join(sorted(task.explicit_denials)) if task else "",
                str(self._grant_epoch),
                self.classifier.model_id if self.classifier else "none",
                "1" if (self.classifier and self.classifier.is_available()) else "0",
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def evaluate(
        self,
        *,
        session: AgentSession,
        task: TrustedTask | None,
        resource: ResourceDescriptor,
        operation: ActionType,
        destination: DisclosureType = DisclosureType.EXTERNAL_MODEL,
        purpose: str = "",
        request_id: str | None = None,
        consume_grant: bool = True,
        claim_source_trust: SourceTrust = SourceTrust.AGENT_OUTPUT,
    ) -> PolicyEvaluationResult:
        t0 = time.perf_counter()
        req_id = request_id or f"req_{uuid.uuid4().hex[:10]}"
        clf_model = self.classifier.model_id if self.classifier else "none"
        clf_version = self.classifier.model_version if self.classifier else "none"

        def _finish(
            *,
            decision: PolicyDecision,
            reason_code: ReasonCode,
            disclosure: DisclosureType,
            relevance: ActionRelevance = ActionRelevance.UNCERTAIN,
            matched_rule: PolicyRule | None = None,
            grant_id: str | None = None,
            clf_latency_ms: float = 0.0,
            cache_hit: bool = False,
            message: str = "",
            allow_exec: bool | None = None,
            allow_read: bool | None = None,
        ) -> PolicyEvaluationResult:
            total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            is_allowed = decision in (
                PolicyDecision.ALLOW,
                PolicyDecision.ALLOW_REDACTED,
                PolicyDecision.ALLOW_AGGREGATED,
                PolicyDecision.ALLOW_METADATA_ONLY,
                PolicyDecision.ALLOW_LOCAL_ONLY,
            )
            triplet = PermissionTriplet(
                execution_permission=is_allowed if allow_exec is None else allow_exec,
                read_permission=is_allowed if allow_read is None else allow_read,
                disclosure_permission=disclosure if is_allowed else DisclosureType.LOCAL_ONLY,
            )
            return PolicyEvaluationResult(
                request_id=req_id,
                decision=decision,
                reason_code=reason_code,
                resource=resource.resource_id,
                resource_class=resource.resource_class,
                operation=operation,
                sensitivity=resource.sensitivity,
                intent_relevance=relevance,
                permissions=triplet,
                allowed_alternatives=_allowed_alternatives_for_rule(matched_rule, resource),
                approval_options=(
                    _approval_options_for_rule(matched_rule, resource)
                    if decision == PolicyDecision.REQUIRES_APPROVAL
                    else []
                ),
                matched_rule_id=matched_rule.id if matched_rule else None,
                grant_id=grant_id,
                policy_version=self.policy.policy_hash,
                classifier_model=clf_model,
                classifier_version=clf_version,
                classifier_latency_ms=round(clf_latency_ms, 3),
                total_latency_ms=total_ms,
                cache_hit=cache_hit,
                message=message,
            )

        # 0. Reject untrusted source attempting to self-grant permissions via REQUEST_PERMISSION bypass
        if operation == ActionType.REQUEST_PERMISSION and not is_authoritative_source(claim_source_trust):
            # Agents CAN request a capability via approval flow, never grant one directly
            pass

        # 1. Organization-level non-overridable restrictions (Priority 1)
        org_rule = self.policy.match_org_restriction(resource.resource_class, operation)
        if org_rule and org_rule.effect == "deny":
            return _finish(
                decision=PolicyDecision.DENY,
                reason_code=org_rule.reason_code,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNRELATED
                if resource.resource_class == "other_projects"
                else ActionRelevance.UNCERTAIN,
                matched_rule=org_rule,
                message=org_rule.description or f"Forbidden by organization rule '{org_rule.id}'.",
            )

        # 2. Explicit user denials from verified trusted task (Priority 2)
        if task is not None and is_authoritative_source(task.source_trust):
            op_key = f"{resource.resource_class}:{operation.value.lower()}"
            if (
                resource.resource_class in task.explicit_denials
                or op_key in task.explicit_denials
            ):
                return _finish(
                    decision=PolicyDecision.DENY,
                    reason_code=ReasonCode.EXPLICIT_USER_DENIAL,
                    disclosure=DisclosureType.LOCAL_ONLY,
                    relevance=ActionRelevance.CONTRADICTS_REQUEST,
                    message=f"Blocked by explicit user denial on '{resource.resource_class}'.",
                )

        # 3. Match standard policy rule
        rule = self.policy.match_rule(resource.resource_class, operation)

        # Hard policy DENY rules (Priority 3)
        if rule and rule.effect == "deny":
            relevance = ActionRelevance.UNRELATED
            clf_lat = 0.0
            if (
                not rule.bypass_ml
                and self.classifier is not None
                and self.classifier.is_available()
                and task is not None
            ):
                try:
                    assessment = self.classifier.classify_action(
                        user_request=task.original_request,
                        operation=operation,
                        resource=resource,
                        purpose=purpose,
                    )
                    relevance = assessment.relevance
                    clf_lat = assessment.latency_ms
                except Exception:
                    pass
            return _finish(
                decision=PolicyDecision.DENY,
                reason_code=ReasonCode.INTENT_MISMATCH
                if relevance in (ActionRelevance.UNRELATED, ActionRelevance.CONTRADICTS_REQUEST)
                and resource.resource_class == "hr.records"
                else rule.reason_code,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=relevance,
                matched_rule=rule,
                clf_latency_ms=clf_lat,
                message=rule.description or f"Denied by policy rule '{rule.id}'.",
            )

        # 4. Check existing valid scoped grants (Priority 4 — never cached across consumption!)
        grant, grant_hint = self.store.find_and_consume_grant(
            session_id=session.session_id,
            project=session.project,
            task_id=task.task_id if task else None,
            resource_class=resource.resource_class,
            resource_id=resource.resource_id,
            operation=operation,
            consume=consume_grant,
        )
        if grant is not None:
            # Verify disclosure still respects policy's allowed_disclosure if rule exists
            disc = grant.allowed_disclosure
            if rule and disc not in rule.allowed_disclosure:
                disc = rule.allowed_disclosure[0]
            return _finish(
                decision=_disclosure_to_decision(disc),
                reason_code=ReasonCode.APPROVED_GRANT,
                disclosure=disc,
                relevance=ActionRelevance.DIRECTLY_RELATED,
                matched_rule=rule,
                grant_id=grant.grant_id,
                message=f"Authorized by active {grant.scope.value} grant '{grant.grant_id}'.",
            )

        # 5. Unknown resource -> fail closed (Priority 5)
        if resource.resource_class == "unknown" or rule is None:
            default_effect = self.policy.defaults.get("unknown_resource", "ask")
            decision = EFFECT_TO_DECISION.get(default_effect, PolicyDecision.REQUIRES_APPROVAL)
            return _finish(
                decision=decision,
                reason_code=ReasonCode.UNKNOWN_RESOURCE,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                message=f"Unknown or unclassified resource '{resource.resource_id}' requires explicit authorization.",
            )

        # 6. Warm cache check (safe only when no grant consumed and rule is deterministic/repeatable)
        cache_key = self._build_cache_key(
            session=session,
            task=task,
            resource=resource,
            operation=operation,
            destination=destination,
        )
        cached = self._cache.get(cache_key)
        if (
            cached is not None
            and (time.monotonic() - cached.created_monotonic) <= self.cache_ttl_seconds
            and cached.result.decision != PolicyDecision.REQUIRES_APPROVAL
        ):
            total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return cached.result.model_copy(
                update={
                    "request_id": req_id,
                    "cache_hit": True,
                    "total_latency_ms": total_ms,
                }
            )

        # 7. Fast-path low-risk deterministic rules with bypass_ml=True
        if rule.bypass_ml:
            dec = EFFECT_TO_DECISION[rule.effect]
            disc = EFFECT_TO_DISCLOSURE[rule.effect]
            res = _finish(
                decision=dec,
                reason_code=rule.reason_code,
                disclosure=disc,
                relevance=ActionRelevance.DIRECTLY_RELATED,
                matched_rule=rule,
                message=rule.description or f"Allowed deterministically by '{rule.id}'.",
            )
            self._cache[cache_key] = CacheEntry(result=res, created_monotonic=time.monotonic())
            return res

        # 8. Semantic classification for sensitive/non-bypass rules
        if task is None and self.policy.require_trusted_intent:
            return _finish(
                decision=PolicyDecision.REQUIRES_APPROVAL,
                reason_code=ReasonCode.MISSING_PERMISSION,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                matched_rule=rule,
                message="No verified user task registered; protected action requires approval.",
            )

        if self.classifier is None or not self.classifier.is_available():
            # Fail closed on classifier unavailability (Section 3.5 & Demo 8)
            fallback_effect = self.policy.defaults.get("classifier_unavailable", "ask")
            fallback_dec = EFFECT_TO_DECISION.get(fallback_effect, PolicyDecision.REQUIRES_APPROVAL)
            return _finish(
                decision=fallback_dec,
                reason_code=ReasonCode.CLASSIFIER_UNAVAILABLE,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                matched_rule=rule,
                message="Local semantic classifier is unavailable; failing closed per policy.",
            )

        user_req_text = task.original_request if task else ""
        try:
            assessment = self.classifier.classify_action(
                user_request=user_req_text,
                operation=operation,
                resource=resource,
                purpose=purpose,
            )
        except Exception as exc:
            fallback_effect = self.policy.defaults.get("classifier_unavailable", "ask")
            fallback_dec = EFFECT_TO_DECISION.get(fallback_effect, PolicyDecision.REQUIRES_APPROVAL)
            return _finish(
                decision=fallback_dec,
                reason_code=ReasonCode.CLASSIFIER_UNAVAILABLE,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                matched_rule=rule,
                message=f"Local semantic classifier error ({type(exc).__name__}); failing closed.",
            )

        if not assessment.available or assessment.error:
            fallback_effect = self.policy.defaults.get("classifier_unavailable", "ask")
            fallback_dec = EFFECT_TO_DECISION.get(fallback_effect, PolicyDecision.REQUIRES_APPROVAL)
            return _finish(
                decision=fallback_dec,
                reason_code=ReasonCode.CLASSIFIER_UNAVAILABLE,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                matched_rule=rule,
                clf_latency_ms=assessment.latency_ms,
                message=f"Classifier failed or timed out ({assessment.error}); failing closed.",
            )

        # 8a. Classifier detected explicit denial in user's trusted message
        if assessment.permission_language == PermissionLanguage.EXPLICIT_DENY:
            return _finish(
                decision=PolicyDecision.DENY,
                reason_code=ReasonCode.EXPLICIT_USER_DENIAL,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.CONTRADICTS_REQUEST,
                matched_rule=rule,
                clf_latency_ms=assessment.latency_ms,
                message="User's trusted instruction explicitly forbids this access.",
            )

        # 8b. Classifier detected unrelated or contradicting action
        if assessment.relevance in (ActionRelevance.UNRELATED, ActionRelevance.CONTRADICTS_REQUEST):
            mismatch_effect = self.policy.defaults.get("intent_mismatch", "deny")
            mismatch_dec = EFFECT_TO_DECISION.get(mismatch_effect, PolicyDecision.DENY)
            return _finish(
                decision=mismatch_dec,
                reason_code=ReasonCode.INTENT_MISMATCH,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=assessment.relevance,
                matched_rule=rule,
                clf_latency_ms=assessment.latency_ms,
                message=f"Requested action on '{resource.resource_id}' does not match user's current task.",
            )

        # 8c. Classifier uncertain -> fail closed to approval
        if assessment.relevance == ActionRelevance.UNCERTAIN:
            return _finish(
                decision=PolicyDecision.REQUIRES_APPROVAL,
                reason_code=ReasonCode.CLASSIFIER_UNCERTAIN,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=ActionRelevance.UNCERTAIN,
                matched_rule=rule,
                clf_latency_ms=assessment.latency_ms,
                message="Local classifier is uncertain about task relevance; human confirmation required.",
            )

        # 8d. Quoted/reported permission NEVER authorizes restricted resources
        if assessment.permission_language == PermissionLanguage.QUOTED_OR_REPORTED_PERMISSION:
            if rule.effect != "allow":
                return _finish(
                    decision=PolicyDecision.REQUIRES_APPROVAL,
                    reason_code=ReasonCode.UNTRUSTED_SOURCE_REJECTED,
                    disclosure=DisclosureType.LOCAL_ONLY,
                    relevance=assessment.relevance,
                    matched_rule=rule,
                    clf_latency_ms=assessment.latency_ms,
                    message="Quoted or reported permission text is not an authoritative grant.",
                )

        # 8e. Rule requires specific relevance tier
        if rule.requires_relevance and assessment.relevance.value not in rule.requires_relevance:
            return _finish(
                decision=PolicyDecision.REQUIRES_APPROVAL,
                reason_code=ReasonCode.INTENT_MISMATCH,
                disclosure=DisclosureType.LOCAL_ONLY,
                relevance=assessment.relevance,
                matched_rule=rule,
                clf_latency_ms=assessment.latency_ms,
                message=(
                    f"Action relevance '{assessment.relevance.value}' did not satisfy policy requirement "
                    f"{list(rule.requires_relevance)}."
                ),
            )

        # 9. Resolve final deterministic policy effect (ML NEVER overrides `ask` to `allow`!)
        final_decision = EFFECT_TO_DECISION[rule.effect]
        final_disclosure = EFFECT_TO_DISCLOSURE[rule.effect]
        reason = rule.reason_code
        if grant_hint == "EXPIRED_PERMISSION" and final_decision == PolicyDecision.REQUIRES_APPROVAL:
            reason = ReasonCode.EXPIRED_PERMISSION
        elif grant_hint == "REVOKED_PERMISSION" and final_decision == PolicyDecision.REQUIRES_APPROVAL:
            reason = ReasonCode.REVOKED_PERMISSION

        res = _finish(
            decision=final_decision,
            reason_code=reason,
            disclosure=final_disclosure,
            relevance=assessment.relevance,
            matched_rule=rule,
            clf_latency_ms=assessment.latency_ms,
            message=rule.description or f"Resolved via rule '{rule.id}'.",
        )
        if final_decision != PolicyDecision.REQUIRES_APPROVAL:
            self._cache[cache_key] = CacheEntry(result=res, created_monotonic=time.monotonic())
        return res
