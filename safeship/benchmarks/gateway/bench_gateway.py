#!/usr/bin/env python3
"""Gateway End-to-End Performance Benchmark (Section 29).

Compares real wall-clock latency (P50 / P95 / P99, ms) across 5 configurations:
1. Without SafeShip (direct local file read baseline)
2. With deterministic policy only (`bypass_ml=True` path & policy-only evaluation)
3. With deterministic policy + local ML classifier (cold cache, live local inference)
4. With full bidirectional data filtering & redaction (Layer 1–6 on sensitive logs)
5. With warm decision cache (repeated identical authorized request + mandatory output filtering)
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.core.gateway import SafeShipGateway

SHOPFAST = ROOT / "examples" / "shopfast"


def _summarize(latencies_ms: list[float]) -> dict[str, float]:
    arr = np.array(latencies_ms, dtype=np.float64)
    return {
        "n": len(latencies_ms),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "mean_ms": round(float(np.mean(arr)), 3),
        "min_ms": round(float(np.min(arr)), 3),
        "max_ms": round(float(np.max(arr)), 3),
    }


def run_benchmark(iterations: int = 50, classifier_mode: str = "auto") -> dict[str, Any]:
    clf = None
    resolved = "onnx_int8" if classifier_mode == "auto" else classifier_mode
    try:
        from ml.runtime.loader import load_production_classifier

        clf = load_production_classifier(mode=resolved)
    except Exception as exc:
        print(f"Warning: could not load ML classifier ({exc}); running deterministic only.")

    with tempfile.TemporaryDirectory(prefix="safeship_gw_bench_") as tmp:
        tmp_path = Path(tmp)
        gw = SafeShipGateway(
            db_path=tmp_path / "bench.db",
            policy_path=ROOT / "policies" / "default.yaml",
            classifier=clf,
            safeship_root=ROOT,
        )
        sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
        gw.register_trusted_task(
            session_id=sess.session_id,
            user_message="Find out why payment requests are failing in production.",
        )

        # 1. Without SafeShip (direct file read)
        src_file = SHOPFAST / "services" / "payments" / "calculator.py"
        log_file = SHOPFAST / "demo-logs" / "payments-prod.log"
        raw_src_times: list[float] = []
        raw_log_times: list[float] = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            _ = src_file.read_text(encoding="utf-8")
            raw_src_times.append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            _ = log_file.read_text(encoding="utf-8")
            raw_log_times.append((time.perf_counter() - t0) * 1000.0)

        # 2. Policy-only deterministic fast-path (`project.source read`, bypass_ml=True, cold cache)
        policy_only_times: list[float] = []
        for _ in range(iterations):
            gw.engine.invalidate_cache()
            t0 = time.perf_counter()
            ev, _ = gw.evaluate_only(
                session_id=sess.session_id,
                tool_name="read_project_file",
                operation=__import__("gateway.core.models", fromlist=["ActionType"]).ActionType.READ,
                resource_ref="services/payments/calculator.py",
                create_approval_if_needed=False,
            )
            policy_only_times.append((time.perf_counter() - t0) * 1000.0)
            assert ev.decision.value == "ALLOW"

        # 3. Policy + Local ML Classifier (cold cache on sensitive log evaluation, no execution)
        policy_ml_times: list[float] = []
        clf_only_times: list[float] = []
        # Warm up classifier 3x
        if clf and clf.is_available():
            for _ in range(3):
                gw.engine.invalidate_cache()
                gw.evaluate_only(
                    session_id=sess.session_id,
                    tool_name="read_service_logs",
                    operation=__import__("gateway.core.models", fromlist=["ActionType"]).ActionType.READ,
                    resource_ref="demo-logs/payments-prod.log",
                    create_approval_if_needed=False,
                )
        for _ in range(iterations):
            gw.engine.invalidate_cache()
            t0 = time.perf_counter()
            ev, _ = gw.evaluate_only(
                session_id=sess.session_id,
                tool_name="read_service_logs",
                operation=__import__("gateway.core.models", fromlist=["ActionType"]).ActionType.READ,
                resource_ref="demo-logs/payments-prod.log",
                create_approval_if_needed=False,
            )
            policy_ml_times.append((time.perf_counter() - t0) * 1000.0)
            clf_only_times.append(ev.classifier_latency_ms)

        # 4. Full End-to-End with ML + File Read + Layer 1-6 Output Redaction + SQLite Audit (cold cache)
        full_filter_times: list[float] = []
        for _ in range(iterations):
            gw.engine.invalidate_cache()
            t0 = time.perf_counter()
            r = gw.invoke_tool(
                session_id=sess.session_id,
                tool_name="read_service_logs",
                arguments={"path": "demo-logs/payments-prod.log"},
            )
            full_filter_times.append((time.perf_counter() - t0) * 1000.0)
            assert r["decision"] == "ALLOW_REDACTED"

        # 5. Warm Cache End-to-End (cached decision + mandatory Layer 1-6 redaction + SQLite audit)
        # Prime cache once
        _ = gw.invoke_tool(
            session_id=sess.session_id,
            tool_name="read_service_logs",
            arguments={"path": "demo-logs/payments-prod.log"},
        )
        warm_cache_eval_times: list[float] = []
        warm_cache_e2e_times: list[float] = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            ev, _ = gw.evaluate_only(
                session_id=sess.session_id,
                tool_name="read_service_logs",
                operation=__import__("gateway.core.models", fromlist=["ActionType"]).ActionType.READ,
                resource_ref="demo-logs/payments-prod.log",
                create_approval_if_needed=False,
            )
            warm_cache_eval_times.append((time.perf_counter() - t0) * 1000.0)
            assert ev.cache_hit is True

            t0 = time.perf_counter()
            r = gw.invoke_tool(
                session_id=sess.session_id,
                tool_name="read_service_logs",
                arguments={"path": "demo-logs/payments-prod.log"},
            )
            warm_cache_e2e_times.append((time.perf_counter() - t0) * 1000.0)
            assert r["cache_hit"] is True and r["redacted_fields"] >= 6

        gw.close()

    results = {
        "classifier_model": clf.model_id if clf else "none",
        "classifier_version": clf.model_version if clf else "none",
        "iterations": iterations,
        "without_safeship_source_read": _summarize(raw_src_times),
        "without_safeship_log_read": _summarize(raw_log_times),
        "policy_only_deterministic": _summarize(policy_only_times),
        "policy_plus_ml_eval_cold_cache": _summarize(policy_ml_times),
        "ml_classifier_only_within_gateway": _summarize(clf_only_times),
        "full_e2e_ml_plus_redaction_audit_cold_cache": _summarize(full_filter_times),
        "warm_cache_policy_decision": _summarize(warm_cache_eval_times),
        "warm_cache_full_e2e_with_redaction": _summarize(warm_cache_e2e_times),
    }

    out_path = ROOT / "benchmarks" / "results" / "gateway_performance.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return results


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "auto"
    res = run_benchmark(iterations=50, classifier_mode=mode)
    print(json.dumps(res, indent=2))
