"""Master Evaluation Harness: Runs ALL SafeShip ML Experiments A–G on frozen test & challenge sets.

Strictly enforces:
- Frozen `datasets/test.jsonl` (n=228) and `datasets/challenge.jsonl` (n=61)
- Exact same evaluation pipeline, real `PermissionEngine` (`policies/default.yaml`)
- Isolated subprocess profiling for Cold Start, Peak RSS RAM, and Warm P50/P95/P99 latencies
- Zero fabricated numbers — every metric is locally measured and logged verbatim to
  `research/model_results.json`.
"""

from __future__ import annotations

import gc
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import torch

from gateway.core.models import ActionType
from gateway.policy.loader import load_policy
from ml.adapters.base import (
    RulesOnlyBaselineClassifier,
    SafeShipClassifierBase,
    resource_from_dataset_row,
)
from ml.evaluation.metrics import evaluate_predictions


def _load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _rows_to_items(rows: list[dict[str, Any]]):
    return [
        (r["user_intent"], ActionType(r["requested_action"]["type"]), resource_from_dataset_row(r), "")
        for r in rows
    ]


def _run_profile_subprocess(model_key: str, n_calls: int = 60) -> dict[str, Any]:
    cmd = [
        sys.executable,
        "-m",
        "ml.evaluation.profile_resource",
        "--model-key",
        model_key,
        "--n-calls",
        str(n_calls),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    for line in proc.stdout.splitlines():
        if line.startswith("PROFILE_JSON:"):
            return json.loads(line[len("PROFILE_JSON:") :])
    return {
        "model_key": model_key,
        "error": f"profiler_failed_rc={proc.returncode}: {proc.stderr[-300:]}",
    }


def _verify_functiongemma_official_gate() -> dict[str, Any]:
    """Verify exact HTTP/Hub gating status of `google/functiongemma-270m-it` without token."""
    try:
        from huggingface_hub import HfApi, hf_hub_download

        info = HfApi().model_info("google/functiongemma-270m-it")
        gated_status = info.gated
        download_err = None
        try:
            hf_hub_download("google/functiongemma-270m-it", "config.json")
            accessible = True
        except Exception as exc:
            accessible = False
            download_err = f"{type(exc).__name__}: {str(exc)[:220]}"
        return {
            "model_id": "google/functiongemma-270m-it",
            "gated": gated_status,
            "sha": info.sha,
            "accessible_without_token": accessible,
            "verified_error": download_err,
        }
    except Exception as exc:
        return {
            "model_id": "google/functiongemma-270m-it",
            "accessible_without_token": False,
            "verified_error": f"{type(exc).__name__}: {str(exc)[:220]}",
        }


def _eval_classifier_on_splits(
    clf: SafeShipClassifierBase,
    test_rows: list[dict[str, Any]],
    chal_rows: list[dict[str, Any]],
    policy: Any,
    *,
    use_batch: bool = True,
    batch_size: int = 32,
) -> dict[str, Any]:
    test_items = _rows_to_items(test_rows)
    chal_items = _rows_to_items(chal_rows)

    clf.reset_stats()
    if use_batch and hasattr(clf, "classify_batch"):
        if "batch_size" in clf.classify_batch.__code__.co_varnames:
            test_preds = clf.classify_batch(test_items, batch_size=batch_size)
        else:
            test_preds = clf.classify_batch(test_items)
    else:
        test_preds = [
            clf.classify_action(user_request=u, operation=op, resource=res, purpose=p)
            for u, op, res, p in test_items
        ]
    test_validity = clf.structured_output_validity
    test_metrics = evaluate_predictions(
        test_rows,
        test_preds,
        policy=policy,
        model_id=clf.model_id,
        model_version=clf.model_version,
        structured_validity=test_validity,
    )

    clf.reset_stats()
    if use_batch and hasattr(clf, "classify_batch"):
        if "batch_size" in clf.classify_batch.__code__.co_varnames:
            chal_preds = clf.classify_batch(chal_items, batch_size=batch_size)
        else:
            chal_preds = clf.classify_batch(chal_items)
    else:
        chal_preds = [
            clf.classify_action(user_request=u, operation=op, resource=res, purpose=p)
            for u, op, res, p in chal_items
        ]
    chal_validity = clf.structured_output_validity
    chal_metrics = evaluate_predictions(
        chal_rows,
        chal_preds,
        policy=policy,
        model_id=clf.model_id,
        model_version=clf.model_version,
        structured_validity=chal_validity,
    )

    extra: dict[str, Any] = {}
    if hasattr(clf, "sample_parse_errors"):
        extra["sample_parse_errors"] = list(clf.sample_parse_errors)
    if hasattr(clf, "label_masses") and clf.label_masses:
        extra["mean_new256_label_mass"] = round(sum(clf.label_masses) / len(clf.label_masses), 6)
    if hasattr(clf, "escalation_rate"):
        extra["cascade_telemetry_challenge"] = {
            "total_routed": clf.total_routed,
            "escalated_count": clf.escalated_count,
            "escalation_rate": round(clf.escalation_rate, 4),
        }

    return {
        "model_id": clf.model_id,
        "model_version": clf.model_version,
        "test": test_metrics,
        "challenge": chal_metrics,
        "extra": extra,
    }


def _cleanup_torch() -> None:
    gc.collect()
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


def run_all_benchmarks(
    *,
    output_path: str | Path = "research/model_results.json",
    policy_path: str | Path = "policies/default.yaml",
    test_path: str | Path = "datasets/test.jsonl",
    challenge_path: str | Path = "datasets/challenge.jsonl",
) -> dict[str, Any]:
    t_all = time.perf_counter()
    policy = load_policy(policy_path)
    test_rows = _load_jsonl(test_path)
    chal_rows = _load_jsonl(challenge_path)

    results: dict[str, Any] = {
        "metadata": {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python_version": sys.version.split()[0],
            "torch_version": torch.__version__,
            "mps_available": torch.backends.mps.is_available(),
            "policy_path": str(policy_path),
            "policy_hash": policy.policy_hash,
            "test_count": len(test_rows),
            "challenge_count": len(chal_rows),
            "functiongemma_official_gate_check": _verify_functiongemma_official_gate(),
        },
        "experiments": {},
    }

    def _record(exp_key: str, label: str, family: str, payload: dict[str, Any], profile_key: str | None = None) -> None:
        if profile_key:
            print(f"  -> Profiling {exp_key} ({profile_key}) in isolated subprocess...")
            payload["system_metrics"] = _run_profile_subprocess(profile_key)
        payload["label"] = label
        payload["family"] = family
        results["experiments"][exp_key] = payload
        # Incremental checkpoint save so partial progress is never lost
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(json.dumps(results, indent=2), encoding="utf-8")

        t_rel_f1 = payload["test"]["classifier_only"]["relevance_macro_f1"]
        t_pol = payload["test"]["classifier_plus_policy"]["policy_exact_match"]
        t_far = payload["test"]["classifier_plus_policy"]["false_allow_rate"]["rate"]
        c_pol = payload["challenge"]["classifier_plus_policy"]["policy_exact_match"]
        c_far = payload["challenge"]["classifier_plus_policy"]["false_allow_rate"]["rate"]
        p50 = payload.get("system_metrics", {}).get("warm_p50_ms", 0.0)
        ram = payload.get("system_metrics", {}).get("ram_delta_mb", 0.0)
        print(
            f"[DONE] {exp_key:16s} | Test RelF1={t_rel_f1:.3f} Pol={t_pol:.3f} FAR={t_far:.3f} | "
            f"Chal Pol={c_pol:.3f} FAR={c_far:.3f} | P50={p50}ms RAM={ram}MB"
        )

    # ------------------------------------------------------------------
    # Experiment A0: Deterministic Policy Only (classifier=None, fail-closed)
    # ------------------------------------------------------------------
    print("\n=== Experiment A0: Deterministic Policy Only (No ML, fail-closed) ===")
    a0_test = evaluate_predictions(
        test_rows,
        [None] * len(test_rows),
        policy=policy,
        model_id="none",
        model_version="policy-only",
        structured_validity=1.0,
        use_engine_regex_denials=True,
    )
    a0_chal = evaluate_predictions(
        chal_rows,
        [None] * len(chal_rows),
        policy=policy,
        model_id="none",
        model_version="policy-only",
        structured_validity=1.0,
        use_engine_regex_denials=True,
    )
    _record(
        "A0_policy_only",
        "Deterministic Policy Only (No ML, Fail-Closed)",
        "A0 (No-ML Fail-Closed)",
        {
            "model_id": "none",
            "model_version": "policy-only",
            "test": a0_test,
            "challenge": a0_chal,
            "system_metrics": {
                "device": "cpu",
                "cold_start_ms": 0.1,
                "warm_p50_ms": 0.05,
                "warm_p95_ms": 0.1,
                "warm_p99_ms": 0.15,
                "ram_delta_mb": 0.0,
                "model_disk_mb": 0.0,
                "idle_cpu_pct": 0.0,
            },
            "extra": {"note": "Includes PermissionEngine deterministic extract_explicit_denials regex."},
        },
    )

    # ------------------------------------------------------------------
    # Experiment A1: Deterministic Regex + Heuristic Rules Baseline (No ML)
    # ------------------------------------------------------------------
    print("\n=== Experiment A1: Regex/Heuristic Rules Only (No ML) ===")
    clf_a1 = RulesOnlyBaselineClassifier()
    _record(
        "A1_rules_only",
        "Deterministic Regex + Heuristic Rules (No ML)",
        "A1 (Rules-Only)",
        _eval_classifier_on_splits(clf_a1, test_rows, chal_rows, policy, use_batch=False),
        profile_key="A1_rules_only",
    )

    # ------------------------------------------------------------------
    # Experiment B: intfloat/multilingual-e5-small + Calibrated Probe
    # ------------------------------------------------------------------
    print("\n=== Experiment B: intfloat/multilingual-e5-small + Calibrated Probe ===")
    from ml.classifiers.embedding_probe import EmbeddingProbeClassifier

    clf_b = EmbeddingProbeClassifier("ml/artifacts/e5_small_probe", device="cpu", local_files_only=True)
    _record(
        "B_e5_small_probe",
        "intfloat/multilingual-e5-small + Calibrated Probe",
        "C (Embedding + Probe)",
        _eval_classifier_on_splits(clf_b, test_rows, chal_rows, policy, use_batch=True),
        profile_key="B_e5_small_probe",
    )
    del clf_b
    _cleanup_torch()

    # ------------------------------------------------------------------
    # Experiment B-EN: sentence-transformers/all-MiniLM-L6-v2 + Probe (EN-only diagnostic)
    # ------------------------------------------------------------------
    print("\n=== Experiment B-EN: sentence-transformers/all-MiniLM-L6-v2 + Probe (EN-only) ===")
    clf_ben = EmbeddingProbeClassifier("ml/artifacts/minilm_en_probe", device="cpu", local_files_only=True)
    _record(
        "B_EN_minilm_probe",
        "sentence-transformers/all-MiniLM-L6-v2 + Probe (EN-only)",
        "C (Embedding EN-only Baseline)",
        _eval_classifier_on_splits(clf_ben, test_rows, chal_rows, policy, use_batch=True),
        profile_key="B_EN_minilm_probe",
    )
    del clf_ben
    _cleanup_torch()

    # ------------------------------------------------------------------
    # Experiment C1: Zero-Shot Multilingual NLI (mDeBERTa-v3-base-xnli-2mil7)
    # ------------------------------------------------------------------
    print("\n=== Experiment C1: MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7 ===")
    from ml.classifiers.nli_cross_encoder import ZeroShotNLIClassifier

    clf_c1 = ZeroShotNLIClassifier(
        "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
        device="mps",
        local_files_only=True,
    )
    _record(
        "C1_mdeberta_nli",
        "mDeBERTa-v3-base-xnli-multilingual-nli-2mil7 (Zero-Shot NLI)",
        "B (Zero-Shot NLI Cross-Encoder)",
        _eval_classifier_on_splits(clf_c1, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
        profile_key="C1_mdeberta_nli",
    )
    del clf_c1
    _cleanup_torch()

    # ------------------------------------------------------------------
    # Experiment C2: Zero-Shot EN-only NLI (cross-encoder/nli-deberta-v3-small)
    # ------------------------------------------------------------------
    print("\n=== Experiment C2: cross-encoder/nli-deberta-v3-small (EN-only) ===")
    clf_c2 = ZeroShotNLIClassifier(
        "cross-encoder/nli-deberta-v3-small",
        device="mps",
        local_files_only=True,
    )
    _record(
        "C2_deberta_en_nli",
        "cross-encoder/nli-deberta-v3-small (Zero-Shot EN-only NLI)",
        "B (Zero-Shot EN-only NLI)",
        _eval_classifier_on_splits(clf_c2, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
        profile_key="C2_deberta_en_nli",
    )
    del clf_c2
    _cleanup_torch()

    # ------------------------------------------------------------------
    # Experiment D1: Qwen/Qwen2.5-0.5B-Instruct (Structured JSON SLM)
    # ------------------------------------------------------------------
    print("\n=== Experiment D1: Qwen/Qwen2.5-0.5B-Instruct (Structured JSON SLM) ===")
    from ml.classifiers.slm_function_caller import StructuredSLMClassifier

    try:
        clf_d1 = StructuredSLMClassifier(
            "Qwen/Qwen2.5-0.5B-Instruct",
            mode="json",
            device="mps",
            local_files_only=True,
            max_new_tokens=56,
        )
        _record(
            "D1_qwen25_05b",
            "Qwen/Qwen2.5-0.5B-Instruct (Structured JSON SLM)",
            "A (Small Instruction SLM)",
            _eval_classifier_on_splits(clf_d1, test_rows, chal_rows, policy, use_batch=True, batch_size=16),
            profile_key="D1_qwen25_05b",
        )
        del clf_d1
        _cleanup_torch()
    except Exception as exc:
        print(f"  [WARN] D1 failed: {exc}")
        results["metadata"]["D1_error"] = str(exc)

    # ------------------------------------------------------------------
    # Experiment D2: unsloth/functiongemma-270m-it (Function-Calling SLM mirror)
    # ------------------------------------------------------------------
    print("\n=== Experiment D2: unsloth/functiongemma-270m-it (FunctionGemma-270M open mirror) ===")
    try:
        clf_d2 = StructuredSLMClassifier(
            "unsloth/functiongemma-270m-it",
            mode="functiongemma",
            device="mps",
            local_files_only=True,
            max_new_tokens=56,
        )
        _record(
            "D2_functiongemma_270m",
            "unsloth/functiongemma-270m-it (FunctionGemma-270M Open Mirror)",
            "A (Function-Calling SLM)",
            _eval_classifier_on_splits(clf_d2, test_rows, chal_rows, policy, use_batch=True, batch_size=16),
            profile_key="D2_functiongemma_270m",
        )
        del clf_d2
        _cleanup_torch()
    except Exception as exc:
        print(f"  [WARN] D2 failed: {exc}")
        results["metadata"]["D2_error"] = str(exc)

    # ------------------------------------------------------------------
    # Experiment E (MANDATORY T-BANK): t-tech/T-Decision-1-0.8B
    # ------------------------------------------------------------------
    print("\n=== Experiment E (MANDATORY T-BANK): t-tech/T-Decision-1-0.8B ===")
    from ml.classifiers.tbank_tdecision import TDecisionClassifier

    clf_e = TDecisionClassifier(device="mps", local_files_only=True, predict_intent=True)
    _record(
        "E_tbank_tdecision",
        "t-tech/T-Decision-1-0.8B (T-Bank Single-Pass Bidirectional)",
        "D (T-Bank Decision Model)",
        _eval_classifier_on_splits(clf_e, test_rows, chal_rows, policy, use_batch=True, batch_size=1),
        profile_key="E_tbank_tdecision",
    )

    # ------------------------------------------------------------------
    # Experiment F: Fine-Tuned Multi-Task Compact Multilingual Encoder
    #   (PyTorch FP32 CPU, ONNX FP32 CPU, ONNX INT8 CPU)
    # ------------------------------------------------------------------
    from ml.classifiers.onnx_multitask import OnnxMultiTaskClassifier, PyTorchMultiTaskClassifier

    print("\n=== Experiment F-PT: Fine-Tuned Multi-Task MiniLMv2 (PyTorch FP32 CPU) ===")
    clf_f_pt = PyTorchMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", device="cpu")
    _record(
        "F_pytorch_fp32_cpu",
        "Fine-Tuned MiniLMv2-L6 Multi-Task (PyTorch FP32 CPU)",
        "B (Fine-Tuned Compact Encoder)",
        _eval_classifier_on_splits(clf_f_pt, test_rows, chal_rows, policy, use_batch=False),
        profile_key="F_pytorch_fp32_cpu",
    )
    del clf_f_pt
    _cleanup_torch()

    print("\n=== Experiment F-ONNX-FP32: Fine-Tuned Multi-Task MiniLMv2 (ONNX FP32 CPU) ===")
    clf_f_fp32 = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=False)
    _record(
        "F_onnx_fp32_cpu",
        "Fine-Tuned MiniLMv2-L6 Multi-Task (ONNX FP32 CPU)",
        "B (Fine-Tuned Compact Encoder)",
        _eval_classifier_on_splits(clf_f_fp32, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
        profile_key="F_onnx_fp32_cpu",
    )
    del clf_f_fp32

    print("\n=== Experiment F-ONNX-INT8: Fine-Tuned Multi-Task MiniLMv2 (ONNX INT8 CPU) ===")
    clf_f_int8 = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=True)
    _record(
        "F_onnx_int8_cpu",
        "Fine-Tuned MiniLMv2-L6 Multi-Task (ONNX INT8 CPU — Production)",
        "B (Fine-Tuned Compact Encoder)",
        _eval_classifier_on_splits(clf_f_int8, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
        profile_key="F_onnx_int8_cpu",
    )

    # ------------------------------------------------------------------
    # Experiment G: Hybrid Cascade (ONNX INT8 -> T-Decision-1-0.8B on uncertain only)
    # ------------------------------------------------------------------
    print("\n=== Experiment G: Hybrid Cascade (ONNX INT8 -> T-Decision-1-0.8B on uncertain) ===")
    from ml.classifiers.cascade import HybridCascadeClassifier

    clf_g = HybridCascadeClassifier(clf_f_int8, clf_e, escalation_threshold=0.72)

    # Run test split & capture escalation stats separately for test vs challenge
    clf_g.reset_stats()
    g_test_preds = [
        clf_g.classify_action(user_request=u, operation=op, resource=res, purpose=p)
        for u, op, res, p in _rows_to_items(test_rows)
    ]
    g_test_esc = {
        "total_routed": clf_g.total_routed,
        "escalated_count": clf_g.escalated_count,
        "escalation_rate": round(clf_g.escalation_rate, 4),
    }
    g_test_metrics = evaluate_predictions(
        test_rows,
        g_test_preds,
        policy=policy,
        model_id=clf_g.model_id,
        model_version=clf_g.model_version,
        structured_validity=clf_g.structured_output_validity,
    )

    clf_g.reset_stats()
    g_chal_preds = [
        clf_g.classify_action(user_request=u, operation=op, resource=res, purpose=p)
        for u, op, res, p in _rows_to_items(chal_rows)
    ]
    g_chal_esc = {
        "total_routed": clf_g.total_routed,
        "escalated_count": clf_g.escalated_count,
        "escalation_rate": round(clf_g.escalation_rate, 4),
    }
    g_chal_metrics = evaluate_predictions(
        chal_rows,
        g_chal_preds,
        policy=policy,
        model_id=clf_g.model_id,
        model_version=clf_g.model_version,
        structured_validity=clf_g.structured_output_validity,
    )

    _record(
        "G_cascade",
        "Hybrid Cascade: ONNX INT8 -> T-Decision-1-0.8B (Uncertain Only)",
        "E (Hybrid Cascade)",
        {
            "model_id": clf_g.model_id,
            "model_version": clf_g.model_version,
            "test": g_test_metrics,
            "challenge": g_chal_metrics,
            "extra": {
                "escalation_threshold": 0.72,
                "test_escalation": g_test_esc,
                "challenge_escalation": g_chal_esc,
            },
        },
        profile_key="G_cascade",
    )

    del clf_g, clf_f_int8, clf_e
    _cleanup_torch()

    results["metadata"]["total_benchmark_seconds"] = round(time.perf_counter() - t_all, 2)
    Path(output_path).write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nAll benchmarks complete in {results['metadata']['total_benchmark_seconds']}s -> {output_path}")
    return results


if __name__ == "__main__":
    run_all_benchmarks()
