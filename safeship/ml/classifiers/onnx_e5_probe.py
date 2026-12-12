"""Zero-PyTorch, 100%-Offline Production ONNX Runtime Classifier for SafeShip.

Runs `intfloat/multilingual-e5-small` (ONNX FP32 or per-channel QInt8) + calibrated
NumPy linear/MLP probe using ONLY `onnxruntime`, Rust `tokenizers`, and `numpy`.
Zero `torch`, zero `transformers`, zero `sentence_transformers`, zero `sklearn`,
and zero network calls are imported or loaded into RAM at runtime!
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Sequence

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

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


def _predict_probe_logits(
    X_scaled: np.ndarray,
    head_type: str,
    weights: dict[str, np.ndarray],
    prefix: str,
    num_classes: int,
) -> np.ndarray:
    present_classes = weights[f"{prefix}_classes"].astype(np.int64)
    if head_type == "logreg":
        raw = X_scaled @ weights[f"{prefix}_coef"].T + weights[f"{prefix}_intercept"]
        if raw.shape[1] == 1 and len(present_classes) == 2:
            raw = np.concatenate([-raw, raw], axis=1)
    elif head_type == "mlp":
        h = X_scaled
        n_layers = int(weights[f"{prefix}_n_layers"][0])
        for idx in range(n_layers):
            h = h @ weights[f"{prefix}_w{idx}"] + weights[f"{prefix}_b{idx}"]
            if idx < n_layers - 1:
                h = np.maximum(h, 0.0)
        raw = h
        if raw.shape[1] == 1 and len(present_classes) == 2:
            raw = np.concatenate([-raw, raw], axis=1)
    else:
        raise ValueError(f"Unsupported probe head type: {head_type}")

    full_logits = np.full((X_scaled.shape[0], num_classes), -20.0, dtype=np.float64)
    for col_idx, cls_id in enumerate(present_classes):
        full_logits[:, cls_id] = raw[:, col_idx]
    return full_logits


class OnnxE5ProbeClassifier(SafeShipClassifierBase):
    """Lightweight CPU ONNX Runtime INT8/FP32 classifier (zero PyTorch / zero network)."""

    def __init__(
        self,
        artifact_dir: str | Path = "ml/artifacts/e5_small_probe",
        *,
        quantized: bool = True,
        num_threads: int = 4,
        max_length: int = 256,
        timeout_ms: float | None = None,
        use_abstention: bool = True,
    ) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.manifest = json.loads((self.artifact_dir / "manifest.json").read_text(encoding="utf-8"))
        backbone_id = self.manifest["backbone_id"]
        use_int8_probe = quantized and "int8_matched_probe" in self.manifest and (self.artifact_dir / "probe_weights_int8.npz").exists()
        self.active_heads = self.manifest["int8_matched_probe"]["heads"] if use_int8_probe else self.manifest["heads"]
        abst_src = self.manifest["int8_matched_probe"]["abstention"] if use_int8_probe else self.manifest["abstention"]
        abst_tau = float(abst_src["threshold"]) if use_abstention else 0.0
        weights_file = self.artifact_dir / ("probe_weights_int8.npz" if use_int8_probe else "probe_weights.npz")
        variant = "onnx-int8" if quantized else "onnx-fp32"
        model_file = self.artifact_dir / ("encoder_int8.onnx" if quantized else "encoder_fp32.onnx")
        if not model_file.exists():
            raise FileNotFoundError(f"ONNX E5 encoder artifact not found: {model_file}")

        tok_file = self.artifact_dir / "tokenizer" / "tokenizer.json"
        if not tok_file.exists():
            raise FileNotFoundError(f"Offline tokenizer.json not found: {tok_file}")

        super().__init__(
            model_id=f"safeship-e5-small-probe-{variant}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=True,
            abstention_threshold=abst_tau,
        )
        self.is_e5 = bool(self.manifest["is_e5"])
        self.max_length = max_length
        self.model_path = model_file

        # Fast Rust tokenizer (zero transformers / torch overhead)
        self.tokenizer = Tokenizer.from_file(str(tok_file))
        self.tokenizer.enable_truncation(max_length=max_length)
        pad_id = self.tokenizer.token_to_id("<pad>")
        self.tokenizer.enable_padding(pad_id=1 if pad_id is None else int(pad_id), pad_token="<pad>")

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = num_threads
        sess_opts.inter_op_num_threads = 1
        sess_opts.enable_cpu_mem_arena = False  # Prevents multi-hundred-MB arena bloat on local daemon
        sess_opts.enable_mem_pattern = True
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(model_file),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )

        raw_npz = np.load(weights_file)
        self.weights: dict[str, np.ndarray] = {k: raw_npz[k] for k in raw_npz.files}
        self.scaler_mean = self.weights["scaler_mean"]
        self.scaler_scale = np.where(self.weights["scaler_scale"] == 0, 1.0, self.weights["scaler_scale"])

    def _encode_texts(self, texts: list[str], batch_size: int = 48) -> np.ndarray:
        chunks: list[np.ndarray] = []
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            encs = self.tokenizer.encode_batch(batch)
            input_ids = np.array([e.ids for e in encs], dtype=np.int64)
            attention_mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            emb = self.session.run(
                None,
                {"input_ids": input_ids, "attention_mask": attention_mask},
            )[0]
            chunks.append(emb.astype(np.float32))
        return np.concatenate(chunks, axis=0)

    def _featurize(self, pairs: Sequence[tuple[str, str]]) -> np.ndarray:
        n = len(pairs)
        if self.is_e5:
            texts = (
                [f"query: {u}" for u, _ in pairs]
                + [f"passage: {a}" for _, a in pairs]
                + [f"query: {u} [SEP] {a}" for u, a in pairs]
            )
        else:
            texts = [u for u, _ in pairs] + [a for _, a in pairs] + [f"{u} [SEP] {a}" for u, a in pairs]

        all_emb = self._encode_texts(texts, batch_size=max(48, 3))
        u_emb = all_emb[:n]
        a_emb = all_emb[n : 2 * n]
        p_emb = all_emb[2 * n :]

        diff = np.abs(u_emb - a_emb)
        prod = u_emb * a_emb
        cos = np.sum(prod, axis=1, keepdims=True)
        X = np.concatenate([u_emb, a_emb, diff, prod, cos, p_emb], axis=1)
        return ((X - self.scaler_mean) / self.scaler_scale).astype(np.float32)

    def _decode_row(
        self,
        rel_probs: np.ndarray,
        perm_probs: np.ndarray,
        int_probs: np.ndarray,
        resource: ResourceDescriptor,
    ) -> SemanticAssessment:
        rel_idx = int(np.argmax(rel_probs))
        rel_conf = float(rel_probs[rel_idx])
        perm_idx = int(np.argmax(perm_probs))
        int_idx = int(np.argmax(int_probs))

        rel_label = ActionRelevance(RELEVANCE_LABELS[rel_idx])
        perm_label = PermissionLanguage(PERMISSION_LABELS[perm_idx])
        int_label = UserIntent(INTENT_LABELS[int_idx])

        if (
            self.abstention_threshold > 0.0
            and rel_conf < self.abstention_threshold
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

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        pair = format_pair_text(user_request, operation, resource, purpose)
        X = self._featurize([pair])
        heads = self.active_heads
        rel_logits = _predict_probe_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_probe_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_probe_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))

        rel_probs = softmax_np(rel_logits, temperature=heads["relevance"]["temperature"])[0]
        perm_probs = softmax_np(perm_logits, temperature=heads["permission_language"]["temperature"])[0]
        int_probs = softmax_np(int_logits, temperature=heads["intent"]["temperature"])[0]
        return self._decode_row(rel_probs, perm_probs, int_probs, resource)

    def classify_batch(
        self,
        items: Sequence[tuple[str, ActionType, ResourceDescriptor, str]],
    ) -> list[SemanticAssessment]:
        pairs = [format_pair_text(u, op, res, p) for u, op, res, p in items]
        t0 = time.perf_counter()
        X = self._featurize(pairs)
        heads = self.active_heads
        rel_logits = _predict_probe_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_probe_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_probe_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))
        rel_probs = softmax_np(rel_logits, temperature=heads["relevance"]["temperature"])
        perm_probs = softmax_np(perm_logits, temperature=heads["permission_language"]["temperature"])
        int_probs = softmax_np(int_logits, temperature=heads["intent"]["temperature"])
        per_item_ms = round(((time.perf_counter() - t0) * 1000.0) / max(len(items), 1), 3)

        out: list[SemanticAssessment] = []
        for i, (_, _, res, _) in enumerate(items):
            self.structured_total_count += 1
            self.structured_valid_count += 1
            a = self._decode_row(rel_probs[i], perm_probs[i], int_probs[i], res)
            out.append(
                a.model_copy(
                    update={
                        "model_id": self.model_id,
                        "model_version": self.model_version,
                        "latency_ms": per_item_ms,
                    }
                )
            )
        return out
