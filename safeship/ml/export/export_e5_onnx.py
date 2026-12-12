"""Export `intfloat/multilingual-e5-small` to ONNX FP32 and per-channel ONNX INT8.

Bakes masked mean-pooling and L2 normalization directly into the ONNX graph so
`OnnxEmbeddingProbeClassifier` runs 100% offline via ONNX Runtime CPU with zero
PyTorch dependency at inference time and ~4x smaller disk footprint (~113 MB).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn as nn
import torch.nn.functional as F
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import AutoModel, AutoTokenizer


class E5NormalizedEncoder(nn.Module):
    """Exact SentenceTransformer mean-pooling + L2 normalization wrapper for ONNX export."""

    def __init__(self, backbone_id: str, local_files_only: bool = True) -> None:
        super().__init__()
        self.encoder = AutoModel.from_pretrained(backbone_id, local_files_only=local_files_only)

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        hidden = self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        mask = attention_mask.unsqueeze(-1).to(hidden.dtype)
        summed = torch.sum(hidden * mask, dim=1)
        denom = torch.clamp(mask.sum(dim=1), min=1e-9)
        pooled = summed / denom
        return F.normalize(pooled, p=2, dim=-1)


def export_e5_probe_onnx(
    artifact_dir: str | Path = "ml/artifacts/e5_small_probe",
    val_path: str | Path = "datasets/validation.jsonl",
    opset_version: int = 17,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    art = Path(artifact_dir)
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    backbone_id = manifest["backbone_id"]

    tokenizer = AutoTokenizer.from_pretrained(backbone_id, local_files_only=True)
    tok_dir = art / "tokenizer"
    tokenizer.save_pretrained(str(tok_dir))

    model = E5NormalizedEncoder(backbone_id, local_files_only=True).eval()
    dummy = tokenizer(
        [
            "query: Debug why payments are failing with UPSTREAM_504.",
            "passage: action=READ | resource_class=project.logs | resource=demo-logs/payments-prod.log",
            "query: Debug why payments are failing. [SEP] action=READ | resource_class=project.logs",
        ],
        padding=True,
        truncation=True,
        max_length=256,
        return_tensors="pt",
    )

    fp32_path = art / "encoder_fp32.onnx"
    int8_path = art / "encoder_int8.onnx"

    export_kwargs: dict[str, Any] = dict(
        args=(dummy["input_ids"], dummy["attention_mask"]),
        f=str(fp32_path),
        input_names=["input_ids", "attention_mask"],
        output_names=["embeddings"],
        dynamic_axes={
            "input_ids": {0: "batch_size", 1: "seq_len"},
            "attention_mask": {0: "batch_size", 1: "seq_len"},
            "embeddings": {0: "batch_size"},
        },
        opset_version=opset_version,
        do_constant_folding=True,
    )
    try:
        torch.onnx.export(model, dynamo=False, **export_kwargs)
    except TypeError:
        torch.onnx.export(model, **export_kwargs)

    onnx_model = onnx.load(str(fp32_path))
    onnx.checker.check_model(onnx_model)
    del onnx_model

    # Per-channel QInt8 dynamic quantization preserves embedding cosine geometry cleanly (~4x smaller)
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
        per_channel=True,
    )

    # Verify cosine & embedding parity on validation texts
    val_rows = [json.loads(l) for l in Path(val_path).read_text(encoding="utf-8").splitlines() if l.strip()][:40]
    texts = [f"query: {r['user_intent']}" for r in val_rows]
    enc = tokenizer(texts, padding=True, truncation=True, max_length=256, return_tensors="pt")
    with torch.no_grad():
        pt_emb = model(enc["input_ids"], enc["attention_mask"]).numpy()

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_fp32 = ort.InferenceSession(str(fp32_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])

    ort_in = {
        "input_ids": enc["input_ids"].numpy().astype(np.int64),
        "attention_mask": enc["attention_mask"].numpy().astype(np.int64),
    }
    fp32_emb = sess_fp32.run(None, ort_in)[0]
    int8_emb = sess_int8.run(None, ort_in)[0]

    cos_fp32 = float(np.mean(np.sum(pt_emb * fp32_emb, axis=1)))
    cos_int8 = float(np.mean(np.sum(pt_emb * int8_emb, axis=1)))
    max_diff_fp32 = float(np.max(np.abs(pt_emb - fp32_emb)))
    max_diff_int8 = float(np.max(np.abs(pt_emb - int8_emb)))

    fp32_mb = round(fp32_path.stat().st_size / (1024 * 1024), 2)
    int8_mb = round(int8_path.stat().st_size / (1024 * 1024), 2)
    probe_mb = round((art / "probe_weights.npz").stat().st_size / (1024 * 1024), 2)

    verification = {
        "opset_version": opset_version,
        "onnxruntime_version": ort.__version__,
        "quantization": "QInt8 dynamic per_channel=True",
        "verification_samples": len(val_rows),
        "disk_size_mb": {
            "onnx_fp32_encoder": fp32_mb,
            "onnx_int8_encoder": int8_mb,
            "probe_weights_npz": probe_mb,
            "total_onnx_int8_bundle": round(int8_mb + probe_mb, 2),
            "compression_ratio": round(fp32_mb / max(int8_mb, 0.01), 2),
        },
        "pt_vs_onnx_fp32_mean_cosine": round(cos_fp32, 6),
        "pt_vs_onnx_fp32_max_abs_diff": round(max_diff_fp32, 6),
        "pt_vs_onnx_int8_mean_cosine": round(cos_int8, 6),
        "pt_vs_onnx_int8_max_abs_diff": round(max_diff_int8, 6),
        "export_seconds": round(time.perf_counter() - t0, 2),
        "export_command": f".venv/bin/python -m ml.export.export_e5_onnx --artifact-dir {artifact_dir}",
    }
    (art / "onnx_verification.json").write_text(json.dumps(verification, indent=2), encoding="utf-8")
    manifest["onnx_export"] = verification
    (art / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(
        f"Exported E5 ONNX FP32 ({fp32_mb} MB) & INT8 ({int8_mb} MB + {probe_mb} MB probe = "
        f"{verification['disk_size_mb']['total_onnx_int8_bundle']} MB, {verification['disk_size_mb']['compression_ratio']}x smaller) | "
        f"PT-vs-FP32 cos={cos_fp32:.6f} | PT-vs-INT8 cos={cos_int8:.6f}"
    )
    return verification


def main() -> None:
    parser = argparse.ArgumentParser(description="Export multilingual-e5-small probe encoder to ONNX FP32 & INT8")
    parser.add_argument("--artifact-dir", default="ml/artifacts/e5_small_probe")
    parser.add_argument("--val-path", default="datasets/validation.jsonl")
    parser.add_argument("--opset", type=int, default=17)
    args = parser.parse_args()
    export_e5_probe_onnx(args.artifact_dir, args.val_path, args.opset)


if __name__ == "__main__":
    main()
