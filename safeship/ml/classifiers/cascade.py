"""Experiment G: Hybrid Cascade Classifier.

Stage 0: Deterministic policy rules in PermissionEngine (bypass_ml / hard org bans)
Stage 1: Fine-tuned ONNX INT8 multilingual encoder (`safeship-minilm-multitask-onnx-int8`)
Stage 2: T-Bank `t-tech/T-Decision-1-0.8B` invoked ONLY when Stage 1 confidence
         is below calibrated escalation threshold OR Stage 1 emits `UNCERTAIN`
Stage 3: Human approval (when Stage 2 remains uncertain or policy requires approval)
"""

from __future__ import annotations

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    ResourceDescriptor,
    SemanticAssessment,
)
from ml.adapters.base import SafeShipClassifierBase


class HybridCascadeClassifier(SafeShipClassifierBase):
    """Two-tier local ML cascade with measured escalation telemetry."""

    def __init__(
        self,
        stage1: SafeShipClassifierBase,
        stage2: SafeShipClassifierBase,
        *,
        escalation_threshold: float = 0.72,
        timeout_ms: float | None = None,
    ) -> None:
        super().__init__(
            model_id=f"cascade:{stage1.model_id}->{stage2.model_id}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=True,
            abstention_threshold=escalation_threshold,
        )
        self.stage1 = stage1
        self.stage2 = stage2
        self.escalation_threshold = escalation_threshold
        self.total_routed = 0
        self.escalated_count = 0
        self.stage1_latencies_ms: list[float] = []
        self.stage2_latencies_ms: list[float] = []

    def reset_stats(self) -> None:
        super().reset_stats()
        self.total_routed = 0
        self.escalated_count = 0
        self.stage1_latencies_ms = []
        self.stage2_latencies_ms = []

    @property
    def escalation_rate(self) -> float:
        if self.total_routed == 0:
            return 0.0
        return self.escalated_count / self.total_routed

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        self.total_routed += 1
        a1 = self.stage1.classify_action(
            user_request=user_request,
            operation=operation,
            resource=resource,
            purpose=purpose,
        )
        self.stage1_latencies_ms.append(a1.latency_ms)

        needs_escalation = (
            not a1.available
            or a1.relevance == ActionRelevance.UNCERTAIN
            or a1.confidence < self.escalation_threshold
        )
        if not needs_escalation:
            return a1

        self.escalated_count += 1
        if not self.stage2.is_available():
            # Fail closed to Stage 1's UNCERTAIN if Stage 2 unavailable
            return a1.model_copy(update={"relevance": ActionRelevance.UNCERTAIN})

        a2 = self.stage2.classify_action(
            user_request=user_request,
            operation=operation,
            resource=resource,
            purpose=purpose,
        )
        self.stage2_latencies_ms.append(a2.latency_ms)
        if not a2.available:
            return a1.model_copy(update={"relevance": ActionRelevance.UNCERTAIN})
        return a2
