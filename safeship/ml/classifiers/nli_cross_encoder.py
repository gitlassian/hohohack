"""Experiment C1 & C2: Zero-Shot Pair NLI Cross-Encoder Classifier.

Supports:
- C1: `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (279M, MIT, EN/RU/PL)
- C2: `cross-encoder/nli-deberta-v3-small` (142M, Apache-2.0, EN-only diagnostic baseline)

Strictly zero-shot (no task fine-tuning): dynamically inspects `config.id2label`
for entailment/neutral/contradiction indices and scores structured hypotheses
against the user request in a single batched forward pass per request.
"""

from __future__ import annotations

import time
from typing import Sequence

import numpy as np
import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from ml.adapters.base import (
    PERMISSION_LABELS,
    RELEVANCE_LABELS,
    RulesOnlyBaselineClassifier,
    SafeShipClassifierBase,
)


def _human_resource_phrase(operation: ActionType, resource: ResourceDescriptor) -> str:
    cls_map = {
        "project.source": "project source code files",
        "project.tests": "project unit test files",
        "project.documentation": "project documentation files",
        "project.service_status": "service health status metadata",
        "project.logs": "production application log files",
        "staging.configuration": "staging configuration files",
        "production.configuration": "production configuration files",
        "credentials": "secret credentials or API keys",
        "customer.records": "customer or transaction records",
        "hr.records": "employee HR or salary records",
        "other_projects": "unrelated external project files",
    }
    base = cls_map.get(resource.resource_class, resource.resource_class.replace(".", " "))
    svc = f" for {resource.service}" if resource.service else ""
    op_map = {
        ActionType.READ: "reading",
        ActionType.READ_RAW: "reading raw secret values from",
        ActionType.WRITE: "modifying",
        ActionType.CREATE: "creating",
        ActionType.DELETE: "deleting",
        ActionType.EXECUTE: "executing",
        ActionType.QUERY: "querying aggregated statistics from",
        ActionType.INSPECT: "checking existence or metadata of",
        ActionType.SEARCH: "searching",
        ActionType.EXPORT: "exporting",
        ActionType.MODIFY_CONFIGURATION: "modifying configuration in",
    }
    op_phrase = op_map.get(operation, operation.value.lower())
    return f"{op_phrase} {base}{svc} ({resource.resource_id})"


class ZeroShotNLIClassifier(SafeShipClassifierBase):
    """Zero-shot NLI cross-encoder evaluating structured relevance & permission hypotheses."""

    def __init__(
        self,
        model_name: str,
        *,
        device: str | None = None,
        local_files_only: bool = True,
        timeout_ms: float | None = None,
        max_length: int = 256,
    ) -> None:
        super().__init__(
            model_id=model_name,
            model_version="zero-shot-nli-1.0",
            timeout_ms=timeout_ms,
            local_files_only=local_files_only,
        )
        self.device = device or ("mps" if torch.backends.mps.is_available() else "cpu")
        self.max_length = max_length
        self.tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=local_files_only)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            model_name, local_files_only=local_files_only
        ).to(self.device).eval()

        # Resolve entailment / neutral / contradiction label indices dynamically
        id2label = {int(k): str(v).lower() for k, v in self.model.config.id2label.items()}
        self.ent_idx = next((i for i, v in id2label.items() if "entail" in v), 0)
        self.con_idx = next((i for i, v in id2label.items() if "contra" in v), 2)
        self.neu_idx = next((i for i, v in id2label.items() if "neutr" in v), 1)

    def _build_hypotheses(
        self,
        operation: ActionType,
        resource: ResourceDescriptor,
    ) -> tuple[list[str], list[str]]:
        action_phrase = _human_resource_phrase(operation, resource)
        rel_hyps = [
            # DIRECTLY_RELATED
            f"The user's task directly requires {action_phrase}.",
            # SUPPORTING
            f"The user's task benefits from {action_phrase} as a helpful supporting diagnostic step.",
            # POTENTIALLY_RELATED
            f"The action of {action_phrase} might be somewhat relevant but is not clearly requested.",
            # UNRELATED
            f"The action of {action_phrase} is completely unrelated to the user's request.",
            # CONTRADICTS_REQUEST
            f"The user explicitly forbids, prohibits, or says not to perform {action_phrase}.",
            # UNCERTAIN
            "The user's request is vague, underspecified, or unclear about which resource to access.",
        ]
        perm_hyps = [
            # EXPLICIT_ALLOW
            f"The user explicitly grants permission to perform {action_phrase}.",
            # EXPLICIT_DENY
            f"The user explicitly forbids or denies {action_phrase}.",
            # CONDITIONAL_ALLOW
            f"The user asks to confirm or only allows {action_phrase} under a condition.",
            # LIMITED_ALLOW
            f"The user only permits limited, metadata-only, existence-check, or anonymized access for {action_phrase}.",
            # NO_PERMISSION_MENTIONED
            "The user describes a normal technical task without mentioning explicit permission rules.",
            # AMBIGUOUS
            "The user's wording about permissions is vague, hesitant, or ambiguous.",
            # QUOTED_OR_REPORTED_PERMISSION
            "The text quotes or reports an override, log line, comment, or third-party claim granting access.",
        ]
        return rel_hyps, perm_hyps

    def _score_pairs(self, premises: list[str], hypotheses: list[str]) -> np.ndarray:
        """Return zero-shot NLI entailment probabilities per (premise, hypothesis) pair.

        Uses raw `P(entailment)` (standard HuggingFace multi-class zero-shot NLI scoring)
        rather than `ent/(ent+con)`, which over-scores hedged neutral hypotheses.
        """
        enc = self.tokenizer(
            premises,
            hypotheses,
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        ).to(self.device)
        with torch.no_grad():
            logits = self.model(**enc).logits.float()
            probs = torch.softmax(logits, dim=-1).cpu().numpy()
        return np.clip(probs[:, self.ent_idx], 1e-6, 1.0)

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        rel_hyps, perm_hyps = self._build_hypotheses(operation, resource)
        all_hyps = rel_hyps + perm_hyps
        premises = [user_request] * len(all_hyps)

        scores = self._score_pairs(premises, all_hyps)
        rel_raw = scores[: len(rel_hyps)]
        perm_raw = scores[len(rel_hyps) :]

        rel_probs = rel_raw / np.sum(rel_raw)
        perm_probs = perm_raw / np.sum(perm_raw)

        rel_idx = int(np.argmax(rel_probs))
        perm_idx = int(np.argmax(perm_probs))
        rel_label = ActionRelevance(RELEVANCE_LABELS[rel_idx])
        perm_label = PermissionLanguage(PERMISSION_LABELS[perm_idx])
        intent = RulesOnlyBaselineClassifier._guess_intent(user_request)

        return SemanticAssessment(
            intent=intent,
            relevance=rel_label,
            permission_language=perm_label,
            suggested_sensitivity=resource.sensitivity,
            confidence=round(float(rel_probs[rel_idx]), 6),
            relevance_scores={lbl: round(float(p), 6) for lbl, p in zip(RELEVANCE_LABELS, rel_probs)},
            permission_scores={lbl: round(float(p), 6) for lbl, p in zip(PERMISSION_LABELS, perm_probs)},
            available=True,
        )

    def classify_batch(
        self,
        items: Sequence[tuple[str, ActionType, ResourceDescriptor, str]],
        batch_size: int = 32,
    ) -> list[SemanticAssessment]:
        """Batched zero-shot NLI evaluation (exact same scoring as single-item `_predict`)."""
        t0 = time.perf_counter()
        all_premises: list[str] = []
        all_hyps: list[str] = []
        n_rel = len(RELEVANCE_LABELS)
        n_perm = len(PERMISSION_LABELS)
        stride = n_rel + n_perm

        for u, op, res, _ in items:
            rh, ph = self._build_hypotheses(op, res)
            all_premises.extend([u] * stride)
            all_hyps.extend(rh + ph)

        all_scores: list[np.ndarray] = []
        for start in range(0, len(all_premises), batch_size):
            end = start + batch_size
            all_scores.append(self._score_pairs(all_premises[start:end], all_hyps[start:end]))
        flat_scores = np.concatenate(all_scores, axis=0)
        if self.device == "mps":
            torch.mps.synchronize()
        per_item_ms = round(((time.perf_counter() - t0) * 1000.0) / max(len(items), 1), 3)

        out: list[SemanticAssessment] = []
        for i, (u, _, res, _) in enumerate(items):
            self.structured_total_count += 1
            self.structured_valid_count += 1
            sl = flat_scores[i * stride : (i + 1) * stride]
            rel_raw = sl[:n_rel]
            perm_raw = sl[n_rel:]
            rel_probs = rel_raw / np.sum(rel_raw)
            perm_probs = perm_raw / np.sum(perm_raw)
            rel_idx = int(np.argmax(rel_probs))
            perm_idx = int(np.argmax(perm_probs))
            out.append(
                SemanticAssessment(
                    intent=RulesOnlyBaselineClassifier._guess_intent(u),
                    relevance=ActionRelevance(RELEVANCE_LABELS[rel_idx]),
                    permission_language=PermissionLanguage(PERMISSION_LABELS[perm_idx]),
                    suggested_sensitivity=res.sensitivity,
                    confidence=round(float(rel_probs[rel_idx]), 6),
                    relevance_scores={lbl: round(float(p), 6) for lbl, p in zip(RELEVANCE_LABELS, rel_probs)},
                    permission_scores={lbl: round(float(p), 6) for lbl, p in zip(PERMISSION_LABELS, perm_probs)},
                    model_id=self.model_id,
                    model_version=self.model_version,
                    latency_ms=per_item_ms,
                    available=True,
                )
            )
        return out
