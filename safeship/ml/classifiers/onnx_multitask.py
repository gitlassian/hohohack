"""Experiment F Production Classifier: Fine-Tuned Multi-Task Encoder (PyTorch, ONNX FP32, ONNX INT8).

Loads 100% offline from `ml/artifacts/safeship_minilm_multitask/` with zero network
dependencies, calibrated temperatures, and fail-closed abstention threshold.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Sequence

import numpy as np
import onnxruntime as ort
import torch
from transformers import AutoTokenizer

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from ml.adapters.base import (
    INTENT_LABELS,
    PERMISSION_LABELS,
    RELEVANCE_LABELS,
    SafeShipClassifierBase,
    format_pair_text,
)
from ml.calibration import softmax_np
from ml.training.model import MultiTaskSafeShipModel


def _decode_multitask(
    rel_logits: np.ndarray,
    perm_logits: np.ndarray,
    int_logits: np.ndarray,
    *,
    t_rel: float,
    t_perm: float,
    t_int: float,
    abstention_threshold: float,
    resource: ResourceDescriptor,
) -> SemanticAssessment:
    rel_probs = softmax_np(rel_logits, temperature=t_rel)
    perm_probs = softmax_np(perm_logits, temperature=t_perm)
    int_probs = softmax_np(int_logits, temperature=t_int)

    rel_idx = int(np.argmax(rel_probs))
    perm_idx = int(np.argmax(perm_probs))
    int_idx = int(np.argmax(int_probs))

    rel_conf = float(rel_probs[rel_idx])
    rel_label = ActionRelevance(RELEVANCE_LABELS[rel_idx])
    perm_label = PermissionLanguage(PERMISSION_LABELS[perm_idx])
    int_label = UserIntent(INTENT_LABELS[int_idx])

    # Calibrated abstention guard: fail closed to UNCERTAIN on low-confidence non-deny predictions
    if (
        abstention_threshold > 0.0
        and rel_conf < abstention_threshold
        and perm_label != PermissionLanguage.EXPLICIT_DENY
        and rel_label not in (ActionRelevance.CONTRADICTS_REQUEST, ActionRelevance.UNRELATED)
    ):
        rel_label = ActionRelevance.UNCERTAIN

    return SemanticAssessment(
        intent=int_label,
        relevance=rel_label,
        permission_language=perm_label,
        suggested_sensitivity=resource.sensitivity,
        confidence=round(rel_conf, 6),
        relevance_scores={lbl: round(float(p), 6) for lbl, p in zip(RELEVANCE_LABELS, rel_probs)},
        permission_scores={lbl: round(float(p), 6) for lbl, p in zip(PERMISSION_LABELS, perm_probs)},
        available=True,
    )


class OnnxMultiTaskClassifier(SafeShipClassifierBase):
    """Production CPU ONNX Runtime classifier (INT8 or FP32) — 100% offline."""

    def __init__(
        self,
        artifact_dir: str | Path = "ml/artifacts/safeship_minilm_multitask",
        *,
        quantized: bool = True,
        num_threads: int = 4,
        timeout_ms: float | None = None,
        use_abstention: bool = True,
    ) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.cfg = json.loads((self.artifact_dir / "config.json").read_text(encoding="utf-8"))
        cal = self.cfg["calibration"]
        self.t_rel = float(cal["temperature_relevance"])
        self.t_perm = float(cal["temperature_permission"])
        self.t_int = float(cal["temperature_intent"])
        self.max_length = int(self.cfg.get("max_length", 256))
        abst_tau = float(cal["abstention_threshold"]) if use_abstention else 0.0

        variant = "onnx-int8" if quantized else "onnx-fp32"
        model_file = self.artifact_dir / ("model_int8.onnx" if quantized else "model_fp32.onnx")
        if not model_file.exists():
            raise FileNotFoundError(f"ONNX model artifact missing: {model_file}")

        super().__init__(
            model_id=f"safeship-minilm-multitask-{variant}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=True,
            abstention_threshold=abst_tau,
        )
        self.model_path = model_file
        self.tokenizer = AutoTokenizer.from_pretrained(
            str(self.artifact_dir / "tokenizer"),
            local_files_only=True,
        )
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = num_threads
        sess_opts.inter_op_num_threads = 1
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(model_file),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        text_a, text_b = format_pair_text(user_request, operation, resource, purpose)
        enc = self.tokenizer(
            [text_a],
            [text_b],
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="np",
        )
        ort_inputs = {
            "input_ids": enc["input_ids"].astype(np.int64),
            "attention_mask": enc["attention_mask"].astype(np.int64),
        }
        rel_logits, perm_logits, int_logits = self.session.run(None, ort_inputs)
        return _decode_multitask(
            rel_logits[0],
            perm_logits[0],
            int_logits[0],
            t_rel=self.t_rel,
            t_perm=self.t_perm,
            t_int=self.t_int,
            abstention_threshold=self.abstention_threshold,
            resource=resource,
        )

    def classify_batch(
        self,
        items: Sequence[tuple[str, ActionType, ResourceDescriptor, str]],
        batch_size: int = 32,
    ) -> list[SemanticAssessment]:
        t0 = time.perf_counter()
        out: list[SemanticAssessment] = []
        for start in range(0, len(items), batch_size):
            chunk = items[start : start + batch_size]
            pairs = [format_pair_text(u, op, res, p) for u, op, res, p in chunk]
            enc = self.tokenizer(
                [a for a, _ in pairs],
                [b for _, b in pairs],
                padding=True,
                truncation=True,
                max_length=self.max_length,
                return_tensors="np",
            )
            ort_inputs = {
                "input_ids": enc["input_ids"].astype(np.int64),
                "attention_mask": enc["attention_mask"].astype(np.int64),
            }
            rel_l, perm_l, int_l = self.session.run(None, ort_inputs)
            for i, (_, _, res, _) in enumerate(chunk):
                self.structured_total_count += 1
                self.structured_valid_count += 1
                out.append(
                    _decode_multitask(
                        rel_l[i],
                        perm_l[i],
                        int_l[i],
                        t_rel=self.t_rel,
                        t_perm=self.t_perm,
                        t_int=self.t_int,
                        abstention_threshold=self.abstention_threshold,
                        resource=res,
                    )
                )
        per_item_ms = round(((time.perf_counter() - t0) * 1000.0) / max(len(items), 1), 3)
        return [
            a.model_copy(
                update={
                    "model_id": self.model_id,
                    "model_version": self.model_version,
                    "latency_ms": per_item_ms,
                }
            )
            for a in out
        ]


class PyTorchMultiTaskClassifier(SafeShipClassifierBase):
    """PyTorch FP32 reference wrapper for Experiment F quantization ablation."""

    def __init__(
        self,
        artifact_dir: str | Path = "ml/artifacts/safeship_minilm_multitask",
        *,
        device: str = "cpu",
        timeout_ms: float | None = None,
        use_abstention: bool = True,
    ) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.cfg = json.loads((self.artifact_dir / "config.json").read_text(encoding="utf-8"))
        cal = self.cfg["calibration"]
        self.t_rel = float(cal["temperature_relevance"])
        self.t_perm = float(cal["temperature_permission"])
        self.t_int = float(cal["temperature_intent"])
        self.max_length = int(self.cfg.get("max_length", 256))
        abst_tau = float(cal["abstention_threshold"]) if use_abstention else 0.0

        super().__init__(
            model_id=f"safeship-minilm-multitask-pytorch-fp32-{device}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=True,
            abstention_threshold=abst_tau,
        )
        self.device = device
        self.tokenizer = AutoTokenizer.from_pretrained(
            str(self.artifact_dir / "tokenizer"),
            local_files_only=True,
        )
        self.model = MultiTaskSafeShipModel(
            backbone_id=self.cfg["backbone_id"],
            from_config_only=True,
            config_dict=self.cfg["backbone_config"],
            dropout=float(self.cfg.get("dropout", 0.15)),
        )
        state = torch.load(self.artifact_dir / "pytorch_model.pt", map_location="cpu", weights_only=True)
        self.model.load_state_dict(state)
        self.model = self.model.to(device).eval()

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        text_a, text_b = format_pair_text(user_request, operation, resource, purpose)
        enc = self.tokenizer(
            [text_a],
            [text_b],
            padding=True,
            truncation=True,
            max_length=self.max_length,
            return_tensors="pt",
        ).to(self.device)
        with torch.no_grad():
            rl, pl, il = self.model(enc["input_ids"], enc["attention_mask"])
        if self.device == "mps":
            torch.mps.synchronize()
        return _decode_multitask(
            rl[0].cpu().numpy(),
            pl[0].cpu().numpy(),
            il[0].cpu().numpy(),
            t_rel=self.t_rel,
            t_perm=self.t_perm,
            t_int=self.t_int,
            abstention_threshold=self.abstention_threshold,
            resource=resource,
        )
