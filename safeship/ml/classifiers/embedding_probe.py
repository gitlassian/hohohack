"""Experiment B & B-EN: Pretrained Embedding Backbone + Calibrated Linear/MLP Probe.

Trains probes strictly on `datasets/train.jsonl`, selects probe type + fits
temperature scaling and abstention threshold strictly on `datasets/validation.jsonl`,
and serializes weights cleanly in safe NumPy `.npz` + JSON manifest format (no pickle).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import torch
from sentence_transformers import SentenceTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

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
    INTENT_TO_IDX,
    PERMISSION_LABELS,
    PERMISSION_TO_IDX,
    RELEVANCE_LABELS,
    RELEVANCE_TO_IDX,
    SafeShipClassifierBase,
    format_pair_text,
    resource_from_dataset_row,
)
from ml.calibration import (
    compute_ece,
    fit_temperature,
    softmax_np,
    tune_abstention_threshold,
)


def _is_e5_model(model_name: str) -> bool:
    return "e5" in model_name.lower()


def _extract_pair_features(
    encoder: SentenceTransformer,
    pairs: Sequence[tuple[str, str]],
    *,
    is_e5: bool,
    batch_size: int = 64,
) -> np.ndarray:
    """Encode `(user_request, action_desc)` into `[u, a, |u-a|, u*a, cos(u,a), pair]`."""
    if is_e5:
        u_texts = [f"query: {u}" for u, _ in pairs]
        a_texts = [f"passage: {a}" for _, a in pairs]
        p_texts = [f"query: {u} [SEP] {a}" for u, a in pairs]
    else:
        u_texts = [u for u, _ in pairs]
        a_texts = [a for _, a in pairs]
        p_texts = [f"{u} [SEP] {a}" for u, a in pairs]

    u_emb = encoder.encode(
        u_texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    ).astype(np.float32)
    a_emb = encoder.encode(
        a_texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    ).astype(np.float32)
    p_emb = encoder.encode(
        p_texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    ).astype(np.float32)

    diff = np.abs(u_emb - a_emb)
    prod = u_emb * a_emb
    cos = np.sum(prod, axis=1, keepdims=True)
    return np.concatenate([u_emb, a_emb, diff, prod, cos, p_emb], axis=1)


def _predict_head_logits(
    X_scaled: np.ndarray,
    head_type: str,
    weights: dict[str, np.ndarray],
    prefix: str,
    num_classes: int,
) -> np.ndarray:
    """Compute raw logits over full canonical label space using saved NumPy arrays."""
    present_classes = weights[f"{prefix}_classes"].astype(np.int64)
    if head_type == "logreg":
        coef = weights[f"{prefix}_coef"]
        intercept = weights[f"{prefix}_intercept"]
        raw = X_scaled @ coef.T + intercept
        if raw.shape[1] == 1 and len(present_classes) == 2:
            raw = np.concatenate([-raw, raw], axis=1)
    elif head_type == "mlp":
        h = X_scaled
        n_layers = int(weights[f"{prefix}_n_layers"][0])
        for idx in range(n_layers):
            w = weights[f"{prefix}_w{idx}"]
            b = weights[f"{prefix}_b{idx}"]
            h = h @ w + b
            if idx < n_layers - 1:
                h = np.maximum(h, 0.0)  # ReLU
        raw = h
        if raw.shape[1] == 1 and len(present_classes) == 2:
            raw = np.concatenate([-raw, raw], axis=1)
    else:
        raise ValueError(f"Unknown probe head type: {head_type}")

    # Scatter present classes into full canonical class space (missing classes get -20.0 logit)
    full_logits = np.full((X_scaled.shape[0], num_classes), -20.0, dtype=np.float64)
    for col_idx, cls_id in enumerate(present_classes):
        full_logits[:, cls_id] = raw[:, col_idx]
    return full_logits


def _fit_single_head(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    num_classes: int,
    seed: int,
) -> tuple[str, dict[str, np.ndarray], float, float, float]:
    """Train LogisticRegression & MLP candidates on train only; pick best on validation only."""
    candidates: list[tuple[str, Any, dict[str, np.ndarray]]] = []

    for c_val in (0.5, 2.0, 5.0):
        lr = LogisticRegression(
            C=c_val,
            max_iter=1000,
            class_weight="balanced",
            random_state=seed,
        )
        lr.fit(X_train, y_train)
        w = {
            "classes": lr.classes_.astype(np.int64),
            "coef": lr.coef_.astype(np.float32),
            "intercept": lr.intercept_.astype(np.float32),
        }
        candidates.append(("logreg", lr, w))

    for hidden, alpha in (((256,), 1e-3), ((256, 128), 3e-3)):
        mlp = MLPClassifier(
            hidden_layer_sizes=hidden,
            activation="relu",
            alpha=alpha,
            learning_rate_init=1e-3,
            max_iter=300,
            early_stopping=True,
            validation_fraction=0.15,
            n_iter_no_change=15,
            random_state=seed,
        )
        mlp.fit(X_train, y_train)
        w = {
            "classes": mlp.classes_.astype(np.int64),
            "n_layers": np.array([len(mlp.coefs_)], dtype=np.int64),
        }
        for idx, (cw, cb) in enumerate(zip(mlp.coefs_, mlp.intercepts_)):
            w[f"w{idx}"] = cw.astype(np.float32)
            w[f"b{idx}"] = cb.astype(np.float32)
        candidates.append(("mlp", mlp, w))

    best_f1 = -1.0
    best_type = "logreg"
    best_w: dict[str, np.ndarray] = {}
    best_val_logits = np.zeros((len(y_val), num_classes), dtype=np.float64)

    for head_type, _, w in candidates:
        prefixed = {f"h_{k}": v for k, v in w.items()}
        val_logits = _predict_head_logits(X_val, head_type, prefixed, "h", num_classes)
        preds = np.argmax(val_logits, axis=1)
        present_val = sorted(set(int(v) for v in y_val))
        macro_f1 = float(f1_score(y_val, preds, labels=present_val, average="macro", zero_division=0))
        if macro_f1 > best_f1:
            best_f1 = macro_f1
            best_type = head_type
            best_w = w
            best_val_logits = val_logits

    temp = fit_temperature(best_val_logits, y_val)
    val_probs = softmax_np(best_val_logits, temperature=temp)
    val_ece = compute_ece(val_probs, y_val)
    return best_type, best_w, temp, best_f1, val_ece


def train_embedding_probe(
    *,
    backbone_id: str,
    train_path: str | Path,
    val_path: str | Path,
    output_dir: str | Path,
    seed: int = 20261212,
    device: str | None = None,
    local_files_only: bool = False,
) -> dict[str, Any]:
    """Train a calibrated multi-head embedding probe strictly on train, calibrated on val."""
    t0 = time.perf_counter()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    dev = device or ("mps" if torch.backends.mps.is_available() else "cpu")
    encoder = SentenceTransformer(
        backbone_id,
        device=dev,
        local_files_only=local_files_only,
    )
    is_e5 = _is_e5_model(backbone_id)

    def _load_split(p: str | Path):
        rows = [json.loads(line) for line in Path(p).read_text(encoding="utf-8").splitlines() if line.strip()]
        pairs = []
        y_rel, y_perm, y_int = [], [], []
        for r in rows:
            res = resource_from_dataset_row(r)
            op = ActionType(r["requested_action"]["type"])
            pairs.append(format_pair_text(r["user_intent"], op, res))
            y_rel.append(RELEVANCE_TO_IDX[r["expected_relevance"]])
            y_perm.append(PERMISSION_TO_IDX[r["expected_permission_language"]])
            y_int.append(INTENT_TO_IDX[r["expected_intent"]])
        return pairs, np.array(y_rel, dtype=np.int64), np.array(y_perm, dtype=np.int64), np.array(y_int, dtype=np.int64)

    train_pairs, y_rel_tr, y_perm_tr, y_int_tr = _load_split(train_path)
    val_pairs, y_rel_va, y_perm_va, y_int_va = _load_split(val_path)

    X_tr_raw = _extract_pair_features(encoder, train_pairs, is_e5=is_e5)
    X_va_raw = _extract_pair_features(encoder, val_pairs, is_e5=is_e5)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr_raw).astype(np.float32)
    X_va = scaler.transform(X_va_raw).astype(np.float32)

    rel_type, rel_w, rel_temp, rel_f1, rel_ece = _fit_single_head(
        X_tr, y_rel_tr, X_va, y_rel_va, len(RELEVANCE_LABELS), seed
    )
    perm_type, perm_w, perm_temp, perm_f1, perm_ece = _fit_single_head(
        X_tr, y_perm_tr, X_va, y_perm_va, len(PERMISSION_LABELS), seed + 1
    )
    int_type, int_w, int_temp, int_f1, int_ece = _fit_single_head(
        X_tr, y_int_tr, X_va, y_int_va, len(INTENT_LABELS), seed + 2
    )

    # Tune abstention threshold strictly on validation relevance probabilities
    rel_prefixed = {f"rel_{k}": v for k, v in rel_w.items()}
    val_rel_logits = _predict_head_logits(X_va, rel_type, rel_prefixed, "rel", len(RELEVANCE_LABELS))
    val_rel_probs = softmax_np(val_rel_logits, temperature=rel_temp)
    abst_info = tune_abstention_threshold(
        val_rel_probs,
        y_rel_va,
        uncertain_idx=RELEVANCE_TO_IDX[ActionRelevance.UNCERTAIN.value],
        high_risk_indices=[
            RELEVANCE_TO_IDX[ActionRelevance.CONTRADICTS_REQUEST.value],
            RELEVANCE_TO_IDX[ActionRelevance.UNRELATED.value],
        ],
        min_coverage=0.82,
    )

    # Save weights safely as NumPy npz (zero pickle!)
    arrays: dict[str, np.ndarray] = {
        "scaler_mean": scaler.mean_.astype(np.float32),
        "scaler_scale": scaler.scale_.astype(np.float32),
    }
    for prefix, w_dict in (("rel", rel_w), ("perm", perm_w), ("int", int_w)):
        for k, v in w_dict.items():
            arrays[f"{prefix}_{k}"] = v
    np.savez_compressed(out_dir / "probe_weights.npz", **arrays)

    elapsed_s = round(time.perf_counter() - t0, 2)
    manifest = {
        "model_type": "embedding_probe",
        "backbone_id": backbone_id,
        "is_e5": is_e5,
        "feature_dim": int(X_tr.shape[1]),
        "seed": seed,
        "train_count": len(train_pairs),
        "val_count": len(val_pairs),
        "training_seconds": elapsed_s,
        "heads": {
            "relevance": {
                "type": rel_type,
                "temperature": rel_temp,
                "val_macro_f1": round(rel_f1, 4),
                "val_ece": round(rel_ece, 4),
                "labels": list(RELEVANCE_LABELS),
            },
            "permission_language": {
                "type": perm_type,
                "temperature": perm_temp,
                "val_macro_f1": round(perm_f1, 4),
                "val_ece": round(perm_ece, 4),
                "labels": list(PERMISSION_LABELS),
            },
            "intent": {
                "type": int_type,
                "temperature": int_temp,
                "val_macro_f1": round(int_f1, 4),
                "val_ece": round(int_ece, 4),
                "labels": list(INTENT_LABELS),
            },
        },
        "abstention": abst_info,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


class EmbeddingProbeClassifier(SafeShipClassifierBase):
    """Production & benchmark classifier backed by a pretrained embedding model + calibrated probe."""

    def __init__(
        self,
        artifact_dir: str | Path,
        *,
        device: str = "cpu",
        local_files_only: bool = True,
        timeout_ms: float | None = None,
        use_abstention: bool = True,
    ) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.manifest = json.loads((self.artifact_dir / "manifest.json").read_text(encoding="utf-8"))
        backbone_id = self.manifest["backbone_id"]
        abst_tau = float(self.manifest["abstention"]["threshold"]) if use_abstention else 0.0

        super().__init__(
            model_id=f"probe:{backbone_id}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=local_files_only,
            abstention_threshold=abst_tau,
        )
        self.device = device
        self.is_e5 = bool(self.manifest["is_e5"])
        self.encoder = SentenceTransformer(
            backbone_id,
            device=device,
            local_files_only=local_files_only,
        )
        raw_npz = np.load(self.artifact_dir / "probe_weights.npz")
        self.weights: dict[str, np.ndarray] = {k: raw_npz[k] for k in raw_npz.files}
        self.scaler_mean = self.weights["scaler_mean"]
        self.scaler_scale = np.where(self.weights["scaler_scale"] == 0, 1.0, self.weights["scaler_scale"])

    def _featurize(self, pairs: Sequence[tuple[str, str]]) -> np.ndarray:
        X = _extract_pair_features(self.encoder, pairs, is_e5=self.is_e5, batch_size=64)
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

        # Calibrated abstention fail-closed guard (never suppress EXPLICIT_DENY!)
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
        heads = self.manifest["heads"]
        rel_logits = _predict_head_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_head_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_head_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))

        rel_probs = softmax_np(rel_logits, temperature=heads["relevance"]["temperature"])[0]
        perm_probs = softmax_np(perm_logits, temperature=heads["permission_language"]["temperature"])[0]
        int_probs = softmax_np(int_logits, temperature=heads["intent"]["temperature"])[0]
        return self._decode_row(rel_probs, perm_probs, int_probs, resource)

    def classify_batch(
        self,
        items: Sequence[tuple[str, ActionType, ResourceDescriptor, str]],
    ) -> list[SemanticAssessment]:
        """Fast batched inference for offline evaluation."""
        pairs = [format_pair_text(u, op, res, p) for u, op, res, p in items]
        t0 = time.perf_counter()
        X = self._featurize(pairs)
        heads = self.manifest["heads"]
        rel_logits = _predict_head_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_head_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_head_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))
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


class OnnxEmbeddingProbeClassifier(SafeShipClassifierBase):
    """Production 100%-offline ONNX Runtime INT8/FP32 classifier for `multilingual-e5-small` + Calibrated Probe.

    Runs zero PyTorch at inference time and encodes `[u, a, pair]` in a SINGLE
    batched ONNX Runtime CPU forward pass for low latency and small RAM footprint.
    """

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
        import onnxruntime as ort
        from transformers import AutoTokenizer

        self.artifact_dir = Path(artifact_dir)
        self.manifest = json.loads((self.artifact_dir / "manifest.json").read_text(encoding="utf-8"))
        backbone_id = self.manifest["backbone_id"]
        abst_tau = float(self.manifest["abstention"]["threshold"]) if use_abstention else 0.0
        variant = "onnx-int8" if quantized else "onnx-fp32"
        model_file = self.artifact_dir / ("encoder_int8.onnx" if quantized else "encoder_fp32.onnx")
        if not model_file.exists():
            raise FileNotFoundError(f"ONNX E5 encoder artifact not found: {model_file}")

        super().__init__(
            model_id=f"probe-onnx:{backbone_id}:{variant}",
            model_version="1.0.0",
            timeout_ms=timeout_ms,
            local_files_only=True,
            abstention_threshold=abst_tau,
        )
        self.is_e5 = bool(self.manifest["is_e5"])
        self.max_length = max_length
        self.model_path = model_file

        tok_dir = self.artifact_dir / "tokenizer"
        self.tokenizer = AutoTokenizer.from_pretrained(
            str(tok_dir) if tok_dir.exists() else backbone_id,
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

        raw_npz = np.load(self.artifact_dir / "probe_weights.npz")
        self.weights: dict[str, np.ndarray] = {k: raw_npz[k] for k in raw_npz.files}
        self.scaler_mean = self.weights["scaler_mean"]
        self.scaler_scale = np.where(self.weights["scaler_scale"] == 0, 1.0, self.weights["scaler_scale"])

    def _encode_texts(self, texts: list[str], batch_size: int = 48) -> np.ndarray:
        chunks: list[np.ndarray] = []
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            enc = self.tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=self.max_length,
                return_tensors="np",
            )
            emb = self.session.run(
                None,
                {
                    "input_ids": enc["input_ids"].astype(np.int64),
                    "attention_mask": enc["attention_mask"].astype(np.int64),
                },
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
        heads = self.manifest["heads"]
        rel_logits = _predict_head_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_head_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_head_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))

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
        heads = self.manifest["heads"]
        rel_logits = _predict_head_logits(X, heads["relevance"]["type"], self.weights, "rel", len(RELEVANCE_LABELS))
        perm_logits = _predict_head_logits(
            X, heads["permission_language"]["type"], self.weights, "perm", len(PERMISSION_LABELS)
        )
        int_logits = _predict_head_logits(X, heads["intent"]["type"], self.weights, "int", len(INTENT_LABELS))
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
