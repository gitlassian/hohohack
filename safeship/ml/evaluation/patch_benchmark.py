"""Selective benchmark updater: re-runs only specified experiments and merges into `research/model_results.json`.

Preserves all previously recorded experiments untouched while updating target keys
(e.g., after refining zero-shot NLI scoring for C1/C2 or re-training/re-exporting F/G).
"""

from __future__ import annotations

import argparse
import gc
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import torch

from gateway.policy.loader import load_policy
from ml.evaluation.benchmark_all import (
    _cleanup_torch,
    _eval_classifier_on_splits,
    _load_jsonl,
    _rows_to_items,
    _run_profile_subprocess,
)
from ml.evaluation.metrics import evaluate_predictions


def patch_experiments(
    keys: list[str],
    *,
    results_path: str | Path = "research/model_results.json",
    policy_path: str | Path = "policies/default.yaml",
    test_path: str | Path = "datasets/test.jsonl",
    challenge_path: str | Path = "datasets/challenge.jsonl",
) -> dict[str, Any]:
    path = Path(results_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    policy = load_policy(policy_path)
    test_rows = _load_jsonl(test_path)
    chal_rows = _load_jsonl(challenge_path)

    def _save(exp_key: str, label: str, family: str, payload: dict[str, Any], profile_key: str | None = None) -> None:
        if profile_key:
            print(f"  -> Profiling {exp_key} ({profile_key}) in isolated subprocess...")
            payload["system_metrics"] = _run_profile_subprocess(profile_key)
        payload["label"] = label
        payload["family"] = family
        data["experiments"][exp_key] = payload
        data["metadata"]["last_updated_utc"] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        t_co = payload["test"]["classifier_only"]
        t_cp = payload["test"]["classifier_plus_policy"]
        c_cp = payload["challenge"]["classifier_plus_policy"]
        sm = payload.get("system_metrics", {})
        print(
            f"[UPDATED] {exp_key:20s} | Test RelF1={t_co['relevance_macro_f1']:.3f} PermF1={t_co['permission_macro_f1']:.3f} "
            f"Pol={t_cp['policy_exact_match']:.3f} FAR={t_cp['false_allow_rate']['rate']:.3f} | "
            f"Chal Pol={c_cp['policy_exact_match']:.3f} FAR={c_cp['false_allow_rate']['rate']:.3f} | "
            f"P50={sm.get('warm_p50_ms')}ms RAM={sm.get('ram_delta_mb')}MB"
        )

    for key in keys:
        if key == "B_onnx_fp32_e5_probe":
            from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier

            clf = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=False)
            _save(
                "B_onnx_fp32_e5_probe",
                "intfloat/multilingual-e5-small + Calibrated Probe (ONNX FP32 CPU, Zero-Torch)",
                "C (Embedding + Probe ONNX)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True),
                profile_key="B_onnx_fp32_e5_probe",
            )
            del clf

        elif key == "B_onnx_int8_e5_probe":
            from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier

            clf = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=True)
            _save(
                "B_onnx_int8_e5_probe",
                "intfloat/multilingual-e5-small + Calibrated Probe (ONNX INT8 CPU — Production Winner)",
                "C (Embedding + Probe ONNX INT8)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True),
                profile_key="B_onnx_int8_e5_probe",
            )
            del clf

        elif key == "C1_mdeberta_nli":
            from ml.classifiers.nli_cross_encoder import ZeroShotNLIClassifier

            clf = ZeroShotNLIClassifier(
                "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
                device="mps",
                local_files_only=True,
            )
            _save(
                "C1_mdeberta_nli",
                "mDeBERTa-v3-base-xnli-multilingual-nli-2mil7 (Zero-Shot NLI)",
                "B (Zero-Shot NLI Cross-Encoder)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
                profile_key="C1_mdeberta_nli",
            )
            del clf
            _cleanup_torch()

        elif key == "C2_deberta_en_nli":
            from ml.classifiers.nli_cross_encoder import ZeroShotNLIClassifier

            clf = ZeroShotNLIClassifier(
                "cross-encoder/nli-deberta-v3-small",
                device="mps",
                local_files_only=True,
            )
            _save(
                "C2_deberta_en_nli",
                "cross-encoder/nli-deberta-v3-small (Zero-Shot EN-only NLI)",
                "B (Zero-Shot EN-only NLI)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
                profile_key="C2_deberta_en_nli",
            )
            del clf
            _cleanup_torch()

        elif key == "E_tbank_tdecision":
            from ml.classifiers.tbank_tdecision import TDecisionClassifier

            clf = TDecisionClassifier(device="mps", local_files_only=True, predict_intent=True)
            _save(
                "E_tbank_tdecision",
                "t-tech/T-Decision-1-0.8B (T-Bank Single-Pass Bidirectional)",
                "D (T-Bank Decision Model)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True, batch_size=1),
                profile_key="E_tbank_tdecision",
            )
            del clf
            _cleanup_torch()

        elif key == "F_pytorch_fp32_cpu":
            from ml.classifiers.onnx_multitask import PyTorchMultiTaskClassifier

            clf = PyTorchMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", device="cpu")
            _save(
                "F_pytorch_fp32_cpu",
                "Fine-Tuned MiniLMv2-L6 Multi-Task (PyTorch FP32 CPU)",
                "B (Fine-Tuned Compact Encoder)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=False),
                profile_key="F_pytorch_fp32_cpu",
            )
            del clf
            _cleanup_torch()

        elif key == "F_onnx_fp32_cpu":
            from ml.classifiers.onnx_multitask import OnnxMultiTaskClassifier

            clf = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=False)
            _save(
                "F_onnx_fp32_cpu",
                "Fine-Tuned MiniLMv2-L6 Multi-Task (ONNX FP32 CPU)",
                "B (Fine-Tuned Compact Encoder)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
                profile_key="F_onnx_fp32_cpu",
            )
            del clf

        elif key == "F_onnx_int8_cpu":
            from ml.classifiers.onnx_multitask import OnnxMultiTaskClassifier

            clf = OnnxMultiTaskClassifier("ml/artifacts/safeship_minilm_multitask", quantized=True)
            _save(
                "F_onnx_int8_cpu",
                "Fine-Tuned MiniLMv2-L6 Multi-Task (ONNX INT8 CPU — Production)",
                "B (Fine-Tuned Compact Encoder)",
                _eval_classifier_on_splits(clf, test_rows, chal_rows, policy, use_batch=True, batch_size=32),
                profile_key="F_onnx_int8_cpu",
            )
            del clf

        elif key == "G_cascade":
            from ml.classifiers.cascade import HybridCascadeClassifier
            from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier
            from ml.classifiers.tbank_tdecision import TDecisionClassifier

            s1 = OnnxE5ProbeClassifier("ml/artifacts/e5_small_probe", quantized=True)
            s2 = TDecisionClassifier(device="mps", local_files_only=True, predict_intent=True)
            clf_g = HybridCascadeClassifier(s1, s2, escalation_threshold=0.72)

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

            _save(
                "G_cascade",
                "Hybrid Cascade: E5-Small ONNX INT8 -> T-Decision-1-0.8B (Uncertain Only)",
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
            del clf_g, s1, s2
            _cleanup_torch()
        else:
            raise ValueError(f"Unsupported patch key: {key}")

    return data


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("keys", nargs="+")
    parser.add_argument("--results", default="research/model_results.json")
    args = parser.parse_args()
    patch_experiments(args.keys, results_path=args.results)


if __name__ == "__main__":
    main()
