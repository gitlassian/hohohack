"""Quantization-Aware Probe Training for `encoder_int8.onnx` (`intfloat/multilingual-e5-small`).

Trains the lightweight linear/MLP classification heads directly on the frozen
`encoder_int8.onnx` representations of `datasets/train.jsonl` (n=676) and calibrates
temperature + abstention threshold strictly on `datasets/validation.jsonl` (n=120).
Eliminates FP32->INT8 embedding distribution shift without ever touching test/challenge splits.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.preprocessing import StandardScaler
from tokenizers import Tokenizer

from gateway.core.models import ActionRelevance, ActionType
from ml.adapters.base import (
    INTENT_LABELS,
    INTENT_TO_IDX,
    PERMISSION_LABELS,
    PERMISSION_TO_IDX,
    RELEVANCE_LABELS,
    RELEVANCE_TO_IDX,
    format_pair_text,
    resource_from_dataset_row,
)
from ml.calibration import compute_ece, fit_temperature, softmax_np, tune_abstention_threshold
from ml.classifiers.onnx_e5_probe import _predict_probe_logits


def _encode_onnx(
    session: ort.InferenceSession,
    tokenizer: Tokenizer,
    pairs: list[tuple[str, str]],
    batch_size: int = 48,
) -> np.ndarray:
    n = len(pairs)
    texts = (
        [f"query: {u}" for u, _ in pairs]
        + [f"passage: {a}" for _, a in pairs]
        + [f"query: {u} [SEP] {a}" for u, a in pairs]
    )
    chunks: list[np.ndarray] = []
    for start in range(0, len(texts), batch_size):
        encs = tokenizer.encode_batch(texts[start : start + batch_size])
        emb = session.run(
            None,
            {
                "input_ids": np.array([e.ids for e in encs], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
            },
        )[0]
        chunks.append(emb.astype(np.float32))
    all_emb = np.concatenate(chunks, axis=0)
    u, a, p = all_emb[:n], all_emb[n : 2 * n], all_emb[2 * n :]
    diff = np.abs(u - a)
    prod = u * a
    cos = np.sum(prod, axis=1, keepdims=True)
    return np.concatenate([u, a, diff, prod, cos, p], axis=1)


def train_int8_matched_probe(
    artifact_dir: str | Path = "ml/artifacts/e5_small_probe",
    train_path: str | Path = "datasets/train.jsonl",
    val_path: str | Path = "datasets/validation.jsonl",
    seed: int = 20261212,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    art = Path(artifact_dir)
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))

    tok = Tokenizer.from_file(str(art / "tokenizer" / "tokenizer.json"))
    tok.enable_truncation(max_length=256)
    pad_id = tok.token_to_id("<pad>")
    tok.enable_padding(pad_id=1 if pad_id is None else int(pad_id), pad_token="<pad>")

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(str(art / "encoder_int8.onnx"), sess_options=sess_opts, providers=["CPUExecutionProvider"])

    def _load(p: str | Path):
        rows = [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]
        pairs, yr, yp, yi = [], [], [], []
        for r in rows:
            res = resource_from_dataset_row(r)
            pairs.append(format_pair_text(r["user_intent"], ActionType(r["requested_action"]["type"]), res))
            yr.append(RELEVANCE_TO_IDX[r["expected_relevance"]])
            yp.append(PERMISSION_TO_IDX[r["expected_permission_language"]])
            yi.append(INTENT_TO_IDX[r["expected_intent"]])
        return pairs, np.array(yr, dtype=np.int64), np.array(yp, dtype=np.int64), np.array(yi, dtype=np.int64)

    tr_pairs, yr_tr, yp_tr, yi_tr = _load(train_path)
    va_pairs, yr_va, yp_va, yi_va = _load(val_path)

    X_tr_raw = _encode_onnx(sess, tok, tr_pairs)
    X_va_raw = _encode_onnx(sess, tok, va_pairs)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr_raw).astype(np.float32)
    X_va = scaler.transform(X_va_raw).astype(np.float32)

    def _fit_head(y_tr, y_va, n_cls, s):
        best_f1, best_w, best_logits = -1.0, {}, None
        for c_val in (0.5, 2.0, 5.0):
            lr = LogisticRegression(C=c_val, max_iter=1000, class_weight="balanced", random_state=s)
            lr.fit(X_tr, y_tr)
            w = {
                "classes": lr.classes_.astype(np.int64),
                "coef": lr.coef_.astype(np.float32),
                "intercept": lr.intercept_.astype(np.float32),
            }
            logits = _predict_probe_logits(X_va, "logreg", {f"h_{k}": v for k, v in w.items()}, "h", n_cls)
            preds = np.argmax(logits, axis=1)
            f1 = float(f1_score(y_va, preds, labels=sorted(set(int(v) for v in y_va)), average="macro", zero_division=0))
            if f1 > best_f1:
                best_f1, best_w, best_logits = f1, w, logits
        temp = fit_temperature(best_logits, y_va)
        ece = compute_ece(softmax_np(best_logits, temp), y_va)
        return best_w, temp, best_f1, ece, best_logits

    rel_w, rel_t, rel_f1, rel_ece, val_rel_logits = _fit_head(yr_tr, yr_va, len(RELEVANCE_LABELS), seed)
    perm_w, perm_t, perm_f1, perm_ece, _ = _fit_head(yp_tr, yp_va, len(PERMISSION_LABELS), seed + 1)
    int_w, int_t, int_f1, int_ece, _ = _fit_head(yi_tr, yi_va, len(INTENT_LABELS), seed + 2)

    val_rel_probs = softmax_np(val_rel_logits, rel_t)
    abst = tune_abstention_threshold(
        val_rel_probs,
        yr_va,
        uncertain_idx=RELEVANCE_TO_IDX[ActionRelevance.UNCERTAIN.value],
        high_risk_indices=[
            RELEVANCE_TO_IDX[ActionRelevance.CONTRADICTS_REQUEST.value],
            RELEVANCE_TO_IDX[ActionRelevance.UNRELATED.value],
        ],
        min_coverage=0.82,
    )

    arrays: dict[str, np.ndarray] = {
        "scaler_mean": scaler.mean_.astype(np.float32),
        "scaler_scale": scaler.scale_.astype(np.float32),
    }
    for prefix, w_dict in (("rel", rel_w), ("perm", perm_w), ("int", int_w)):
        for k, v in w_dict.items():
            arrays[f"{prefix}_{k}"] = v
    np.savez_compressed(art / "probe_weights_int8.npz", **arrays)

    int8_meta = {
        "weights_file": "probe_weights_int8.npz",
        "training_seconds": round(time.perf_counter() - t0, 2),
        "heads": {
            "relevance": {"type": "logreg", "temperature": rel_t, "val_macro_f1": round(rel_f1, 4), "val_ece": round(rel_ece, 4)},
            "permission_language": {"type": "logreg", "temperature": perm_t, "val_macro_f1": round(perm_f1, 4), "val_ece": round(perm_ece, 4)},
            "intent": {"type": "logreg", "temperature": int_t, "val_macro_f1": round(int_f1, 4), "val_ece": round(int_ece, 4)},
        },
        "abstention": abst,
    }
    manifest["int8_matched_probe"] = int8_meta
    (art / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Trained INT8-matched probe in {int8_meta['training_seconds']}s: val_rel_f1={rel_f1:.4f}, val_perm_f1={perm_f1:.4f}, val_ece={rel_ece:.4f}")
    return int8_meta


if __name__ == "__main__":
    train_int8_matched_probe()
