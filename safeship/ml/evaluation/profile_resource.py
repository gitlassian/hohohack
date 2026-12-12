"""Isolated subprocess resource & latency profiler for SafeShip candidate models.

Runs a single candidate model in a completely fresh Python process so Cold Start (ms),
Peak Resident RAM delta (psutil RSS MB), Warm P50/P95/P99 latency (ms), Disk Size (MB),
and Idle CPU % are measured honestly with zero cross-model memory contamination.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil

from gateway.core.models import ActionType
from ml.adapters.base import resource_from_dataset_row


def _dir_size_mb(path: Path) -> float:
    if path.is_file():
        return round(path.stat().st_size / (1024 * 1024), 2)
    if not path.exists():
        return 0.0
    total = 0
    seen_inodes: set[int] = set()
    for p in path.rglob("*"):
        if p.is_file():
            try:
                st = p.stat()
                if st.st_ino not in seen_inodes:
                    seen_inodes.add(st.st_ino)
                    total += st.st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


def _hf_model_disk_mb(model_id: str) -> float:
    from huggingface_hub import snapshot_download

    try:
        snap = Path(snapshot_download(model_id, local_files_only=True))
        # Count actual weight files (.safetensors, .bin, .onnx) + tokenizer/config
        total = 0
        for p in snap.rglob("*"):
            if p.is_file():
                real = p.resolve()
                if real.exists():
                    total += real.stat().st_size
        return round(total / (1024 * 1024), 2)
    except Exception:
        return 0.0


def profile_model(
    *,
    model_key: str,
    sample_path: str = "datasets/test.jsonl",
    n_warmup: int = 5,
    n_calls: int = 60,
) -> dict[str, Any]:
    proc = psutil.Process(os.getpid())
    gc.collect()
    baseline_rss_mb = proc.memory_info().rss / (1024 * 1024)

    rows = [json.loads(l) for l in Path(sample_path).read_text(encoding="utf-8").splitlines() if l.strip()]
    sample_items = [
        (r["user_intent"], ActionType(r["requested_action"]["type"]), resource_from_dataset_row(r), "")
        for r in rows[: max(n_calls + n_warmup, 80)]
    ]

    t_cold_start = time.perf_counter()
    disk_mb = 0.0
    device_used = "cpu"

    if model_key == "A1_rules_only":
        from ml.adapters.base import RulesOnlyBaselineClassifier

        clf = RulesOnlyBaselineClassifier()
        disk_mb = 0.0
        device_used = "cpu"
    elif model_key == "B_e5_small_probe":
        from ml.classifiers.embedding_probe import EmbeddingProbeClassifier

        clf = EmbeddingProbeClassifier("ml/artifacts/e5_small_probe", device="cpu", local_files_only=True)
        disk_mb = round(
            _hf_model_disk_mb("intfloat/multilingual-e5-small")
            + _dir_size_mb(Path("ml/artifacts/e5_small_probe")),
            2,
        )
        device_used = "cpu"
    elif model_key == "B_onnx_fp32_e5_probe":
        from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier

        clf = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=False)
        disk_mb = round(
            _dir_size_mb(Path("ml/artifacts/e5_small_probe/encoder_fp32.onnx"))
            + _dir_size_mb(Path("ml/artifacts/e5_small_probe/probe_weights.npz")),
            2,
        )
        device_used = "cpu_onnx"
    elif model_key == "B_onnx_int8_e5_probe":
        from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier

        clf = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=True)
        disk_mb = round(
            _dir_size_mb(Path("ml/artifacts/e5_small_probe/encoder_int8.onnx"))
            + _dir_size_mb(Path("ml/artifacts/e5_small_probe/probe_weights.npz")),
            2,
        )
        device_used = "cpu_onnx_int8"
    elif model_key == "B_EN_minilm_probe":
        from ml.classifiers.embedding_probe import EmbeddingProbeClassifier

        clf = EmbeddingProbeClassifier("ml/artifacts/minilm_en_probe", device="cpu", local_files_only=True)
        disk_mb = round(
            _hf_model_disk_mb("sentence-transformers/all-MiniLM-L6-v2")
            + _dir_size_mb(Path("ml/artifacts/minilm_en_probe")),
            2,
        )
        device_used = "cpu"
    elif model_key == "C1_mdeberta_nli":
        from ml.classifiers.nli_cross_encoder import ZeroShotNLIClassifier

        clf = ZeroShotNLIClassifier(
            "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
            device="mps",
            local_files_only=True,
        )
        disk_mb = _hf_model_disk_mb("MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7")
        device_used = clf.device
    elif model_key == "C2_deberta_en_nli":
        from ml.classifiers.nli_cross_encoder import ZeroShotNLIClassifier

        clf = ZeroShotNLIClassifier(
            "cross-encoder/nli-deberta-v3-small",
            device="mps",
            local_files_only=True,
        )
        disk_mb = _hf_model_disk_mb("cross-encoder/nli-deberta-v3-small")
        device_used = clf.device
    elif model_key == "D1_qwen25_05b":
        from ml.classifiers.slm_function_caller import StructuredSLMClassifier

        clf = StructuredSLMClassifier(
            "Qwen/Qwen2.5-0.5B-Instruct",
            mode="json",
            device="mps",
            local_files_only=True,
        )
        disk_mb = _hf_model_disk_mb("Qwen/Qwen2.5-0.5B-Instruct")
        device_used = clf.device
        n_calls = min(n_calls, 25)
    elif model_key == "D2_functiongemma_270m":
        from ml.classifiers.slm_function_caller import StructuredSLMClassifier

        clf = StructuredSLMClassifier(
            "unsloth/functiongemma-270m-it",
            mode="functiongemma",
            device="mps",
            local_files_only=True,
        )
        disk_mb = _hf_model_disk_mb("unsloth/functiongemma-270m-it")
        device_used = clf.device
        n_calls = min(n_calls, 25)
    elif model_key == "E_tbank_tdecision":
        from ml.classifiers.tbank_tdecision import TDecisionClassifier

        clf = TDecisionClassifier(device="mps", local_files_only=True, predict_intent=True)
        disk_mb = _hf_model_disk_mb("t-tech/T-Decision-1-0.8B")
        device_used = clf.device
        n_calls = min(n_calls, 15)
    elif model_key == "F_pytorch_fp32_cpu":
        from ml.classifiers.onnx_multitask import PyTorchMultiTaskClassifier

        clf = PyTorchMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", device="cpu")
        disk_mb = _dir_size_mb(Path("ml/artifacts/safeship_minilm_multitask/pytorch_model.pt"))
        device_used = "cpu"
    elif model_key == "F_pytorch_fp32_mps":
        from ml.classifiers.onnx_multitask import PyTorchMultiTaskClassifier

        clf = PyTorchMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", device="mps")
        disk_mb = _dir_size_mb(Path("ml/artifacts/safeship_minilm_multitask/pytorch_model.pt"))
        device_used = "mps"
    elif model_key == "F_onnx_fp32_cpu":
        from ml.classifiers.onnx_multitask import OnnxMultiTaskClassifier

        clf = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=False)
        disk_mb = _dir_size_mb(Path("ml/artifacts/safeship_minilm_multitask/model_fp32.onnx"))
        device_used = "cpu_onnx"
    elif model_key == "F_onnx_int8_cpu":
        from ml.classifiers.onnx_multitask import OnnxMultiTaskClassifier

        clf = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=True)
        disk_mb = _dir_size_mb(Path("ml/artifacts/safeship_minilm_multitask/model_int8.onnx"))
        device_used = "cpu_onnx_int8"
    elif model_key == "G_cascade":
        from ml.classifiers.cascade import HybridCascadeClassifier
        from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier
        from ml.classifiers.tbank_tdecision import TDecisionClassifier

        s1 = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=True)
        s2 = TDecisionClassifier(device="mps", local_files_only=True, predict_intent=True)
        clf = HybridCascadeClassifier(s1, s2, escalation_threshold=0.72)
        disk_mb = round(
            _dir_size_mb(Path("ml/artifacts/e5_small_probe/encoder_int8.onnx"))
            + _dir_size_mb(Path("ml/artifacts/e5_small_probe/probe_weights.npz"))
            + _hf_model_disk_mb("t-tech/T-Decision-1-0.8B"),
            2,
        )
        device_used = "cpu_onnx_int8+mps"
        n_calls = min(n_calls, 30)
    else:
        raise ValueError(f"Unknown model_key: {model_key}")

    # First call included in cold start time
    u0, op0, res0, p0 = sample_items[0]
    clf.classify_action(user_request=u0, operation=op0, resource=res0, purpose=p0)
    cold_start_ms = round((time.perf_counter() - t_cold_start) * 1000.0, 2)

    # Warmup
    for i in range(1, n_warmup + 1):
        u, op, res, p = sample_items[i % len(sample_items)]
        clf.classify_action(user_request=u, operation=op, resource=res, purpose=p)

    # Timed warm single-request calls
    latencies: list[float] = []
    peak_rss_mb = proc.memory_info().rss / (1024 * 1024)
    for i in range(n_calls):
        u, op, res, p = sample_items[(i + n_warmup + 1) % len(sample_items)]
        t0 = time.perf_counter()
        clf.classify_action(user_request=u, operation=op, resource=res, purpose=p)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        cur_rss = proc.memory_info().rss / (1024 * 1024)
        if cur_rss > peak_rss_mb:
            peak_rss_mb = cur_rss

    # Sample idle CPU overhead over 0.5s
    proc.cpu_percent(interval=None)
    time.sleep(0.5)
    idle_cpu_pct = round(proc.cpu_percent(interval=None), 2)

    lat_arr = np.array(latencies, dtype=np.float64)
    return {
        "model_key": model_key,
        "model_id": clf.model_id,
        "device": device_used,
        "n_timed_calls": n_calls,
        "cold_start_ms": cold_start_ms,
        "warm_p50_ms": round(float(np.percentile(lat_arr, 50)), 2),
        "warm_p95_ms": round(float(np.percentile(lat_arr, 95)), 2),
        "warm_p99_ms": round(float(np.percentile(lat_arr, 99)), 2),
        "warm_mean_ms": round(float(np.mean(lat_arr)), 2),
        "baseline_rss_mb": round(baseline_rss_mb, 2),
        "peak_rss_mb": round(peak_rss_mb, 2),
        "ram_delta_mb": round(max(0.0, peak_rss_mb - baseline_rss_mb), 2),
        "model_disk_mb": disk_mb,
        "idle_cpu_pct": idle_cpu_pct,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-key", required=True)
    parser.add_argument("--sample-path", default="datasets/test.jsonl")
    parser.add_argument("--n-calls", type=int, default=60)
    args = parser.parse_args()
    res = profile_model(model_key=args.model_key, sample_path=args.sample_path, n_calls=args.n_calls)
    print("PROFILE_JSON:" + json.dumps(res))


if __name__ == "__main__":
    main()
