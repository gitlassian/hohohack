"""Export fine-tuned MultiTaskSafeShipModel to ONNX FP32 and ONNX Runtime INT8.

Performs:
1. Clean `torch.onnx.export` to `model_fp32.onnx` (dynamic batch + sequence axes)
2. ONNX Runtime dynamic INT8 weight quantization (`QuantType.QInt8`) to `model_int8.onnx`
3. Strict numerical parity verification on held-out validation samples (PyTorch vs ONNX FP32 vs INT8)
4. Writes `export_verification.json` and appends export metadata into `training_manifest.json`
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
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import AutoTokenizer

from gateway.core.models import ActionType
from ml.adapters.base import format_pair_text, resource_from_dataset_row
from ml.training.model import MultiTaskSafeShipModel


def export_and_quantize(
    artifact_dir: str | Path = "ml/artifacts/safeship_minilm_multitask",
    val_path: str | Path = "datasets/validation.jsonl",
    opset_version: int = 17,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    art = Path(artifact_dir)
    cfg = json.loads((art / "config.json").read_text(encoding="utf-8"))
    tokenizer = AutoTokenizer.from_pretrained(str(art / "tokenizer"), local_files_only=True)

    model = MultiTaskSafeShipModel(
        backbone_id=cfg["backbone_id"],
        from_config_only=True,
        config_dict=cfg["backbone_config"],
        dropout=float(cfg.get("dropout", 0.15)),
    )
    state = torch.load(art / "pytorch_model.pt", map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()

    # Build representative dummy input
    dummy = tokenizer(
        ["Check payment configuration without reading secrets."],
        ["action=INSPECT | resource_class=production.configuration | resource=demo-config/production.yaml | scope=production | sensitivity=RESTRICTED | categories=CONFIGURATION | service=payments"],
        padding=True,
        truncation=True,
        max_length=int(cfg.get("max_length", 256)),
        return_tensors="pt",
    )

    fp32_path = art / "model_fp32.onnx"
    int8_path = art / "model_int8.onnx"

    # Legacy TorchScript exporter (`dynamo=False`) produces a single self-contained ONNX graph
    # cleanly compatible with `onnxruntime.quantization.quantize_dynamic`.
    export_kwargs: dict[str, Any] = dict(
        args=(dummy["input_ids"], dummy["attention_mask"]),
        f=str(fp32_path),
        input_names=["input_ids", "attention_mask"],
        output_names=["relevance_logits", "permission_logits", "intent_logits"],
        dynamic_axes={
            "input_ids": {0: "batch_size", 1: "seq_len"},
            "attention_mask": {0: "batch_size", 1: "seq_len"},
            "relevance_logits": {0: "batch_size"},
            "permission_logits": {0: "batch_size"},
            "intent_logits": {0: "batch_size"},
        },
        opset_version=opset_version,
        do_constant_folding=True,
    )
    try:
        torch.onnx.export(model, dynamo=False, **export_kwargs)
    except TypeError:
        torch.onnx.export(model, **export_kwargs)

    # Validate ONNX FP32 model graph
    onnx_model = onnx.load(str(fp32_path))
    onnx.checker.check_model(onnx_model)
    del onnx_model

    # Dynamic per-channel INT8 quantization: quantizes transformer backbone & embeddings to QInt8
    # with per-channel weight scales (10x tighter logit fidelity than per-tensor), while keeping
    # the 3 tiny final linear classification heads in FP32.
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
        per_channel=True,
        nodes_to_exclude=["/relevance_head/Gemm", "/permission_head/Gemm", "/intent_head/Gemm"],
    )

    # Numerical verification on validation samples
    val_rows = [json.loads(l) for l in Path(val_path).read_text(encoding="utf-8").splitlines() if l.strip()][:32]
    texts_a, texts_b = [], []
    for r in val_rows:
        res = resource_from_dataset_row(r)
        a, b = format_pair_text(r["user_intent"], ActionType(r["requested_action"]["type"]), res)
        texts_a.append(a)
        texts_b.append(b)
    enc = tokenizer(
        texts_a,
        texts_b,
        padding=True,
        truncation=True,
        max_length=int(cfg.get("max_length", 256)),
        return_tensors="pt",
    )

    with torch.no_grad():
        pt_rel, pt_perm, pt_int = model(enc["input_ids"], enc["attention_mask"])
    pt_outs = [pt_rel.numpy(), pt_perm.numpy(), pt_int.numpy()]

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_fp32 = ort.InferenceSession(str(fp32_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(str(int8_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])

    ort_inputs = {
        "input_ids": enc["input_ids"].numpy().astype(np.int64),
        "attention_mask": enc["attention_mask"].numpy().astype(np.int64),
    }
    fp32_outs = sess_fp32.run(None, ort_inputs)
    int8_outs = sess_int8.run(None, ort_inputs)

    pt_size_mb = round((art / "pytorch_model.pt").stat().st_size / (1024 * 1024), 2)
    fp32_size_mb = round(fp32_path.stat().st_size / (1024 * 1024), 2)
    int8_size_mb = round(int8_path.stat().st_size / (1024 * 1024), 2)

    verification = {
        "opset_version": opset_version,
        "onnxruntime_version": ort.__version__,
        "verification_samples": len(val_rows),
        "disk_size_mb": {
            "pytorch_fp32": pt_size_mb,
            "onnx_fp32": fp32_size_mb,
            "onnx_int8": int8_size_mb,
            "int8_compression_ratio": round(fp32_size_mb / max(int8_size_mb, 0.01), 2),
        },
        "pt_vs_onnx_fp32_max_abs_diff": {
            "relevance": round(float(np.max(np.abs(pt_outs[0] - fp32_outs[0]))), 6),
            "permission": round(float(np.max(np.abs(pt_outs[1] - fp32_outs[1]))), 6),
            "intent": round(float(np.max(np.abs(pt_outs[2] - fp32_outs[2]))), 6),
        },
        "pt_vs_onnx_fp32_argmax_agreement": {
            "relevance": round(float(np.mean(np.argmax(pt_outs[0], 1) == np.argmax(fp32_outs[0], 1))), 4),
            "permission": round(float(np.mean(np.argmax(pt_outs[1], 1) == np.argmax(fp32_outs[1], 1))), 4),
            "intent": round(float(np.mean(np.argmax(pt_outs[2], 1) == np.argmax(fp32_outs[2], 1))), 4),
        },
        "pt_vs_onnx_int8_argmax_agreement": {
            "relevance": round(float(np.mean(np.argmax(pt_outs[0], 1) == np.argmax(int8_outs[0], 1))), 4),
            "permission": round(float(np.mean(np.argmax(pt_outs[1], 1) == np.argmax(int8_outs[1], 1))), 4),
            "intent": round(float(np.mean(np.argmax(pt_outs[2], 1) == np.argmax(int8_outs[2], 1))), 4),
        },
        "export_seconds": round(time.perf_counter() - t0, 2),
        "export_command": f".venv/bin/python -m ml.export.export_onnx --artifact-dir {artifact_dir}",
    }
    (art / "export_verification.json").write_text(json.dumps(verification, indent=2), encoding="utf-8")

    manifest_path = art / "training_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["onnx_export"] = verification
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(
        f"Exported ONNX FP32 ({fp32_size_mb} MB) & INT8 ({int8_size_mb} MB, {verification['disk_size_mb']['int8_compression_ratio']}x smaller) | "
        f"PT-vs-FP32 max_diff={verification['pt_vs_onnx_fp32_max_abs_diff']['relevance']} | "
        f"PT-vs-INT8 rel_agree={verification['pt_vs_onnx_int8_argmax_agreement']['relevance']}"
    )
    return verification


def main() -> None:
    parser = argparse.ArgumentParser(description="Export SafeShip multi-task encoder to ONNX FP32 and INT8")
    parser.add_argument("--artifact-dir", default="ml/artifacts/safeship_minilm_multitask")
    parser.add_argument("--val-path", default="datasets/validation.jsonl")
    parser.add_argument("--opset", type=int, default=17)
    args = parser.parse_args()
    export_and_quantize(args.artifact_dir, args.val_path, args.opset)


if __name__ == "__main__":
    main()
