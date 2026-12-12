# SafeShip — Locally Measured System & Gateway Performance Report

**Hardware:** Apple M4 (10-core arm64, 16 GiB RAM), macOS 26.4.1, Python 3.12.13, ONNX Runtime 1.32.0 (CPU-only, uncontested idle host).<br>
**Active Classifier:** `safeship-e5-small-probe-onnx-int8` (`113.06 MB` on disk, `713.59 MB` RAM Δ, `800.4 ms` cold start, zero `torch`/`transformers`/`sklearn` runtime imports).<br>
**Raw Measured Artifacts:** `benchmarks/results/gateway_performance.json`, `research/model_results.json`, `benchmarks/results/ablation_results.json`, `benchmarks/results/vm_verification.json`.

---

## 1. End-to-End Gateway Overhead Comparison (Section 29, `n = 50` iterations each)

| Configuration | P50 (ms) | P95 (ms) | P99 (ms) | Mean (ms) | Target Met? |
|---|---:|---:|---:|---:|---|
| 1. **Without SafeShip** (direct source file read) | 0.025 | 0.036 | 0.174 | 0.032 | Baseline |
| 1b. **Without SafeShip** (direct log file read) | 0.024 | 0.038 | 0.139 | 0.029 | Baseline |
| 2. **Deterministic Policy Only** (`bypass_ml=True`, cold cache, source read) | **0.554** | **0.859** | **0.969** | 0.597 | **PASS** (single-digit ms) |
| 3. **Policy + Local ML Classifier** (cold cache, ONNX INT8 CPU eval) | **45.137** | **78.308** | **98.712** | 49.281 | **PASS** (≤ 50 ms P50, ≤ 150 ms P95) |
| 3b. *(Isolated ONNX INT8 classifier subprocess, `n=60`)* | **37.55** | **44.96** | **46.52** | 38.10 | **PASS** (≤ 50 ms P50, ≤ 150 ms P95) |
| 4. **Full End-to-End** (ML + File Read + Layer 1–6 Redaction + SQLite WAL Audit, cold cache) | **41.253** | **58.511** | **67.982** | 44.270 | **PASS** |
| 5. **Warm Decision Cache** (policy evaluation only) | **0.600** | **0.660** | **0.692** | 0.605 | **PASS** (≤ 5 ms target) |
| 5b. **Warm Cache + Full E2E** (cached decision + **mandatory** Layer 1–6 Redaction + SQLite Audit) | **1.148** | **1.247** | **1.507** | 1.170 | **PASS** (output filtering NEVER skipped!) |

---

## 2. Engineering Target Compliance Scorecard (Section 13)

| Engineering Target | Goal | Measured (`safeship-e5-small-probe-onnx-int8`) | Status |
|---|---|---|---|
| Model parameters | ≤ 500M | **117.7M** | **PASS** |
| Model weights on disk | ≤ 500 MB | **113.06 MB** | **PASS** |
| Additional resident RAM | ≤ 1,024 MB | **713.59 MB** | **PASS** |
| Warm classifier P50 (CPU) | ≤ 50 ms | **37.55 ms** (isolated) / **43.60 ms** (in-gateway) | **PASS** |
| Warm classifier P95 (CPU) | ≤ 150 ms | **44.96 ms** (isolated) / **76.08 ms** (in-gateway) | **PASS** |
| Cached policy decision | ≤ 5 ms | **0.600 ms** P50 / **0.660 ms** P95 | **PASS** |
| Deterministic lookup (`bypass_ml`) | Low single-digit ms | **0.554 ms** P50 | **PASS** |
| No mandatory GPU | CPU-only | ONNX Runtime `CPUExecutionProvider` | **PASS** |
| Offline local classification | Zero external API | Verified offline (`local_files_only`, zero network) | **PASS** |

---

## 3. Hardware VM Execution Timing (`benchmarks/results/vm_verification.json`)

- **Lima Apple `Virtualization.framework` (`vz`) cold creation + Alpine 3.23 boot + `pytest` provisioning:** `118.95 s` (one-time VM creation; subsequent commands execute inside the running VM in tens of milliseconds).
- **Authorized `pytest tests/test_shopfast.py` executed INSIDE real `vz` Linux VM:** `4 passed in 0.05s`.

---

## 4. Reproducing All Performance Benchmarks

```bash
cd safeship
.venv/bin/python benchmarks/gateway/bench_gateway.py onnx_int8
.venv/bin/python benchmarks/system/run_ablation.py onnx_int8
```
