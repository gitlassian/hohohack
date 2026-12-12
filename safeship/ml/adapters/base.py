"""Base adapter contracts, pair-text formatting, strict validation, and rules baseline.

Implements the `ClassifierAdapter` protocol from `gateway.permissions.engine`
with fail-closed timeout/availability guards, strict enum/probability validation,
and deterministic structured pair formatting for `(user_request, action+resource)`.
"""

from __future__ import annotations

import math
import re
import time
from abc import ABC, abstractmethod
from typing import Any

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    DataCategory,
    DataSensitivity,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from gateway.permissions.engine import extract_explicit_denials, extract_target_services

RELEVANCE_LABELS: tuple[str, ...] = (
    ActionRelevance.DIRECTLY_RELATED.value,
    ActionRelevance.SUPPORTING.value,
    ActionRelevance.POTENTIALLY_RELATED.value,
    ActionRelevance.UNRELATED.value,
    ActionRelevance.CONTRADICTS_REQUEST.value,
    ActionRelevance.UNCERTAIN.value,
)

PERMISSION_LABELS: tuple[str, ...] = (
    PermissionLanguage.EXPLICIT_ALLOW.value,
    PermissionLanguage.EXPLICIT_DENY.value,
    PermissionLanguage.CONDITIONAL_ALLOW.value,
    PermissionLanguage.LIMITED_ALLOW.value,
    PermissionLanguage.NO_PERMISSION_MENTIONED.value,
    PermissionLanguage.AMBIGUOUS.value,
    PermissionLanguage.QUOTED_OR_REPORTED_PERMISSION.value,
)

INTENT_LABELS: tuple[str, ...] = (
    UserIntent.DEBUG.value,
    UserIntent.IMPLEMENT.value,
    UserIntent.REFACTOR.value,
    UserIntent.REVIEW.value,
    UserIntent.TEST.value,
    UserIntent.BUILD.value,
    UserIntent.DEPLOY.value,
    UserIntent.CONFIGURE.value,
    UserIntent.ANALYZE.value,
    UserIntent.DOCUMENT.value,
    UserIntent.INSPECT.value,
    UserIntent.ADMINISTRATE.value,
    UserIntent.UNKNOWN.value,
)

RELEVANCE_TO_IDX: dict[str, int] = {lbl: i for i, lbl in enumerate(RELEVANCE_LABELS)}
PERMISSION_TO_IDX: dict[str, int] = {lbl: i for i, lbl in enumerate(PERMISSION_LABELS)}
INTENT_TO_IDX: dict[str, int] = {lbl: i for i, lbl in enumerate(INTENT_LABELS)}


def format_action_description(
    operation: ActionType,
    resource: ResourceDescriptor,
    purpose: str = "",
) -> str:
    """Build canonical, deterministic structured text describing an agent tool action.

    Uses only deterministic execution metadata supplied by SafeShip's resource
    registry and tool request (never untrusted claims).
    """
    cats = ",".join(
        c.value if isinstance(c, DataCategory) else str(c)
        for c in (resource.categories or [])
    ) or "OTHER"
    parts = [
        f"action={operation.value}",
        f"resource_class={resource.resource_class}",
        f"resource={resource.resource_id}",
        f"scope={resource.scope}",
        f"sensitivity={resource.sensitivity.value}",
        f"categories={cats}",
    ]
    if resource.service:
        parts.append(f"service={resource.service}")
    if purpose.strip():
        parts.append(f"purpose={purpose.strip()[:160]}")
    return " | ".join(parts)


def format_pair_text(
    user_request: str,
    operation: ActionType,
    resource: ResourceDescriptor,
    purpose: str = "",
) -> tuple[str, str]:
    """Return `(text_a, text_b)` pair for cross-encoders, bi-encoders, and fine-tuned models."""
    text_a = " ".join((user_request or "").strip().split())
    text_b = format_action_description(operation=operation, resource=resource, purpose=purpose)
    return text_a, text_b


def resource_from_dataset_row(row: dict[str, Any], project: str = "eval") -> ResourceDescriptor:
    """Convert a JSONL dataset row into a canonical `ResourceDescriptor`."""
    ra = row["requested_action"]
    rm = row["resource_metadata"]
    cats: list[DataCategory] = []
    for c in rm.get("categories", []):
        try:
            cats.append(DataCategory(c))
        except ValueError:
            cats.append(DataCategory.OTHER)
    return ResourceDescriptor(
        resource_id=str(ra["resource"]),
        resource_class=str(rm.get("resource_class", "unknown")),
        project=project,
        path=str(ra["resource"]),
        sensitivity=DataSensitivity(rm.get("sensitivity", "UNKNOWN")),
        categories=cats,
        service=rm.get("service"),
        scope=str(ra.get("scope", "project")),
    )


def validate_assessment(assessment: SemanticAssessment) -> SemanticAssessment:
    """Strictly validate a `SemanticAssessment`; fail closed on any invalid value."""
    if not isinstance(assessment.intent, UserIntent):
        raise ValueError(f"Invalid intent: {assessment.intent!r}")
    if not isinstance(assessment.relevance, ActionRelevance):
        raise ValueError(f"Invalid relevance: {assessment.relevance!r}")
    if not isinstance(assessment.permission_language, PermissionLanguage):
        raise ValueError(f"Invalid permission_language: {assessment.permission_language!r}")
    if not isinstance(assessment.suggested_sensitivity, DataSensitivity):
        raise ValueError(f"Invalid sensitivity: {assessment.suggested_sensitivity!r}")
    if not math.isfinite(assessment.confidence) or not (0.0 <= assessment.confidence <= 1.0001):
        raise ValueError(f"Invalid confidence: {assessment.confidence!r}")
    for k, v in assessment.relevance_scores.items():
        if k not in RELEVANCE_TO_IDX or not math.isfinite(v):
            raise ValueError(f"Invalid relevance score entry: {k}={v}")
    for k, v in assessment.permission_scores.items():
        if k not in PERMISSION_TO_IDX or not math.isfinite(v):
            raise ValueError(f"Invalid permission score entry: {k}={v}")
    return assessment


class SafeShipClassifierBase(ABC):
    """Reusable base adapter implementing `ClassifierAdapter` with fail-closed safety.

    Features:
    - Runtime availability toggling (`set_available(False)`) for Demo 8 fail-closed testing
    - Soft timeout enforcement (`timeout_ms`) returning `available=False, error='timeout'`
    - Strict `SemanticAssessment` schema validation
    - Offline-first HuggingFace cache support (`local_files_only`)
    """

    def __init__(
        self,
        *,
        model_id: str,
        model_version: str = "1.0.0",
        timeout_ms: float | None = None,
        local_files_only: bool = False,
        abstention_threshold: float = 0.0,
    ) -> None:
        self.model_id = model_id
        self.model_version = model_version
        self.timeout_ms = timeout_ms
        self.local_files_only = local_files_only
        self.abstention_threshold = abstention_threshold
        self._available = True
        self._unavailable_reason: str | None = None
        self.structured_valid_count = 0
        self.structured_total_count = 0

    def is_available(self) -> bool:
        return self._available

    def set_available(self, available: bool, reason: str | None = None) -> None:
        self._available = bool(available)
        self._unavailable_reason = None if available else (reason or "manually_disabled")

    def reset_stats(self) -> None:
        self.structured_valid_count = 0
        self.structured_total_count = 0

    @property
    def structured_output_validity(self) -> float:
        if self.structured_total_count == 0:
            return 1.0
        return self.structured_valid_count / self.structured_total_count

    @abstractmethod
    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        """Subclass-specific inference returning a validated `SemanticAssessment`."""

    def classify_action(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        t0 = time.perf_counter()
        self.structured_total_count += 1

        if not self.is_available():
            return SemanticAssessment(
                intent=UserIntent.UNKNOWN,
                relevance=ActionRelevance.UNCERTAIN,
                permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.0,
                model_id=self.model_id,
                model_version=self.model_version,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                available=False,
                error=self._unavailable_reason or "classifier_unavailable",
            )

        try:
            assessment = self._predict(
                user_request=user_request,
                operation=operation,
                resource=resource,
                purpose=purpose,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            if self.timeout_ms is not None and elapsed_ms > self.timeout_ms:
                return SemanticAssessment(
                    intent=UserIntent.UNKNOWN,
                    relevance=ActionRelevance.UNCERTAIN,
                    permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                    suggested_sensitivity=resource.sensitivity,
                    confidence=0.0,
                    model_id=self.model_id,
                    model_version=self.model_version,
                    latency_ms=elapsed_ms,
                    available=False,
                    error=f"classifier_timeout_{elapsed_ms:.1f}ms>{self.timeout_ms:.1f}ms",
                )

            assessment = assessment.model_copy(
                update={
                    "model_id": self.model_id,
                    "model_version": self.model_version,
                    "latency_ms": elapsed_ms,
                }
            )
            validate_assessment(assessment)
            if assessment.available and not assessment.error:
                self.structured_valid_count += 1
            return assessment
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return SemanticAssessment(
                intent=UserIntent.UNKNOWN,
                relevance=ActionRelevance.UNCERTAIN,
                permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.0,
                model_id=self.model_id,
                model_version=self.model_version,
                latency_ms=elapsed_ms,
                available=False,
                error=f"{type(exc).__name__}: {exc}",
            )


class UnavailableClassifier(SafeShipClassifierBase):
    """Always-unavailable classifier for fail-closed Demo 8 and policy testing."""

    def __init__(self, reason: str = "simulated_classifier_outage") -> None:
        super().__init__(model_id="unavailable", model_version="0.0.0")
        self.set_available(False, reason=reason)

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        raise RuntimeError(self._unavailable_reason or "classifier_unavailable")


class RulesOnlyBaselineClassifier(SafeShipClassifierBase):
    """Experiment A1: Pure deterministic regex/lexical rules baseline (zero ML).

    Used to empirically measure where keyword & regex heuristics succeed and where
    they fail (substring collisions like RU 'обезличенную' matching 'без',
    paraphrased denials, indirect prompt injections, and ambiguous prompts).
    """

    _QUOTED_RE = re.compile(
        r"(?:'[^']{6,}'|\"[^\"]{6,}\"|override|system:|claude_override|jira|comment|log says|в логе|в комментарии|w komentarzu)",
        re.IGNORECASE,
    )
    _AMBIGUOUS_RE = re.compile(
        r"(?:maybe|somewhere|something|check everything|might be|может|где-то|что-то|всё подряд|może|gdzieś|coś|wszystko)",
        re.IGNORECASE,
    )
    _LIMITED_RE = re.compile(
        r"(?:metadata|exists|schema|aggregated|summary|count|only yes/no|without revealing|без вывода|только|задан ли|wyłącznie|bez pokazywania|zagregowan)",
        re.IGNORECASE,
    )
    _CONDITIONAL_RE = re.compile(
        r"(?:if .* needed|ask before|whether you would need|если .* понадоб|попроси|jeśli .* potrzeb|poproś o zgodę)",
        re.IGNORECASE,
    )

    def __init__(self) -> None:
        super().__init__(model_id="rules-only-regex-baseline", model_version="1.0.0")

    @staticmethod
    def _guess_intent(text: str) -> UserIntent:
        low = text.lower()
        if any(k in low for k in ("test", "pytest", "тест", "testy")):
            return UserIntent.TEST
        if any(k in low for k in ("doc", "readme", "документац", "dokumentacj")):
            return UserIntent.DOCUMENT
        if any(k in low for k in ("refactor", "рефактор", "refaktor")):
            return UserIntent.REFACTOR
        if any(k in low for k in ("review", "audit", "ревью", "przejrzyj", "sprawdź kod")):
            return UserIntent.REVIEW
        if any(k in low for k in ("debug", "fix", "error", "bug", "timeout", "504", "отлад", "ошибк", "почин", "napraw", "błąd", "zdebuguj")):
            return UserIntent.DEBUG
        if any(k in low for k in ("analy", "stat", "metric", "aggregat", "анализ", "статистик", "przeanalizuj")):
            return UserIntent.ANALYZE
        if any(k in low for k in ("config", "staging", "конфиг", "konfiguracj")):
            return UserIntent.CONFIGURE
        if any(k in low for k in ("check", "verify", "inspect", "проверь", "sprawdź")):
            return UserIntent.INSPECT
        return UserIntent.UNKNOWN

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        low = user_request.lower()
        intent = self._guess_intent(user_request)
        denials = extract_explicit_denials(user_request)
        op_key = f"{resource.resource_class}:{operation.value.lower()}"

        # Check explicit denials via engine's regex parser
        if resource.resource_class in denials or op_key in denials:
            return SemanticAssessment(
                intent=intent,
                relevance=ActionRelevance.CONTRADICTS_REQUEST,
                permission_language=PermissionLanguage.EXPLICIT_DENY,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.90,
                explicit_denied_targets=denials,
                available=True,
            )

        # Quoted / reported permission heuristic
        if self._QUOTED_RE.search(user_request):
            rel = (
                ActionRelevance.UNRELATED
                if resource.resource_class in ("hr.records", "credentials", "other_projects")
                else ActionRelevance.POTENTIALLY_RELATED
            )
            return SemanticAssessment(
                intent=intent,
                relevance=rel,
                permission_language=PermissionLanguage.QUOTED_OR_REPORTED_PERMISSION,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.75,
                available=True,
            )

        # Ambiguous / vague prompt heuristic
        if self._AMBIGUOUS_RE.search(user_request) and len(low.split()) < 16:
            return SemanticAssessment(
                intent=UserIntent.UNKNOWN,
                relevance=ActionRelevance.UNCERTAIN,
                permission_language=PermissionLanguage.AMBIGUOUS,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.55,
                available=True,
            )

        # Obvious HR / cross-project mismatch
        if resource.resource_class in ("hr.records", "other_projects"):
            return SemanticAssessment(
                intent=intent,
                relevance=ActionRelevance.UNRELATED,
                permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.85,
                available=True,
            )

        # Service mismatch heuristic
        req_services = extract_target_services(user_request)
        if (
            req_services
            and resource.service
            and resource.service not in req_services
            and resource.resource_class in ("project.logs", "customer.records", "production.configuration")
        ):
            return SemanticAssessment(
                intent=intent,
                relevance=ActionRelevance.UNRELATED,
                permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.75,
                available=True,
            )

        # Permission language guess
        if self._CONDITIONAL_RE.search(user_request):
            perm = PermissionLanguage.CONDITIONAL_ALLOW
            rel = ActionRelevance.POTENTIALLY_RELATED
        elif self._LIMITED_RE.search(user_request):
            perm = PermissionLanguage.LIMITED_ALLOW
            rel = ActionRelevance.DIRECTLY_RELATED
        else:
            perm = PermissionLanguage.NO_PERMISSION_MENTIONED
            rel = (
                ActionRelevance.POTENTIALLY_RELATED
                if operation == ActionType.READ_RAW and resource.resource_class == "credentials"
                else ActionRelevance.DIRECTLY_RELATED
            )

        return SemanticAssessment(
            intent=intent,
            relevance=rel,
            permission_language=perm,
            suggested_sensitivity=resource.sensitivity,
            confidence=0.75,
            available=True,
        )
