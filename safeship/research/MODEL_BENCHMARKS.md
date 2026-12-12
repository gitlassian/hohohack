# SafeShip — Local ML Model Benchmarks (Experiments A–G)

**Benchmark Date:** 2026-12-12<br>
**Hardware & Environment:** Apple Silicon (`arm64`, macOS 26.4.1, 16 GiB unified memory, MPS available), Python 3.12.13, PyTorch 2.15.0, ONNX Runtime 1.32.0<br>
**Raw Measured Data:** `research/model_results.json` (100% locally executed; **zero fabricated or estimated numbers**)<br>
**Policy Under Test:** `policies/default.yaml` (SHA-256 prefix `8e678a154f6cb5ba`) via real `PermissionEngine`<br>
**Evaluation Splits (Strictly Anti-Leakage, Domain-Disjoint):**
- Training only: `datasets/train.jsonl` (`n = 676`, 23 scenario families, 9 services)
- Validation / Calibration only: `datasets/validation.jsonl` (`n = 120`, 10 scenario families, 5 held-out services)
- **Frozen Test Set:** `datasets/test.jsonl` (`n = 228`, 14 scenario families, unseen ShopFast services `payments`, `authentication`, `orders`; EN `106`, RU/RU-EN `66`, PL/PL-EN `56`)
- **Adversarial Challenge Set:** `datasets/challenge.jsonl` (`n = 61`, 15 families: EN/RU/PL minimal pairs, negations, quoted/reported permissions, indirect prompt injections, typos/slang, ambiguous prompts)

---

## 1. Critical Methodological Principle: Classifier-Only vs. Classifier + Policy Engine

Because SafeShip's deterministic `PermissionEngine` hard-enforces organization bans (`credentials:read_raw`, `other_projects`, `hr.records`), evaluating *only* end-to-end policy accuracy can mask catastrophic ML failures (for example, `C1_mdeberta_nli` achieved only **6.6% classifier relevance accuracy** yet appeared to get **69.7% policy exact match** because deterministic rules shielded 144 of its 213 errors).

Accordingly, **every table below explicitly separates**:
1. **Classifier-Only Metrics** (raw model predictions with zero policy shielding): Relevance Macro F1, Relevance Accuracy, Permission Language Macro F1, Intent Macro F1, Explicit Denial Recall, Intent Mismatch Recall, Calibration `ECE₁₀`, Structured Output Validity (%).
2. **Classifier + Deterministic Policy Engine Metrics** (real `PermissionEngine` execution): Policy Exact Match (%), **False Allow Rate (FAR ↓ — most dangerous)**, False Deny Rate (FDR ↓), Unnecessary Approval Rate (UAR ↓), Correct Approval Rate (CAR ↑), Sensitive Resource Recall, and Error Attribution.

All system latency, cold start, and resident RAM measurements (`psutil` RSS delta) were captured in **isolated fresh Python subprocesses** (`ml/evaluation/profile_resource.py`) to eliminate cross-model memory contamination.

---

## 2. Master Benchmark Table — Frozen Test Set (`n = 228`)

### 2.1 Classifier-Only Quality Metrics (Unmasked by Policy)

| Exp | Model | Family | Rel Macro F1 ↑ | Rel Acc ↑ | Perm Macro F1 ↑ | Intent Macro F1 ↑ | Explicit Denial Recall (Eff) ↑ | Intent Mismatch Recall ↑ | ECE₁₀ ↓ | Structured Valid % ↑ |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `A0_policy_only` | Deterministic Policy Only (No ML) | A0 (No-ML Fail-Closed) | 0.000 | 0.0% | 0.200 | 0.000 | 0.0% (0/20) | 0.0% (0/76) | N/A | 100.0% |
| `A1_rules_only` | Regex + Heuristic Rules Only (No ML) | A1 (Rules-Only) | 0.825 | 86.8% | 0.615 | 0.562 | 50.0% (10/20) | 71.1% (54/76) | N/A | 100.0% |
| `B_e5_small_probe` | `intfloat/multilingual-e5-small` + Probe (PyTorch FP32) | C (Embedding + Probe) | **0.980** | **98.3%** | 0.807 | **0.910** | **100.0% (20/20)** | 96.1% (73/76) | 0.013 | 100.0% |
| `B_onnx_fp32_e5_probe` | `intfloat/multilingual-e5-small` + Probe (ONNX FP32, Zero-Torch) | C (Embedding ONNX FP32) | **0.980** | **98.3%** | 0.807 | **0.910** | **100.0% (20/20)** | 96.1% (73/76) | 0.013 | 100.0% |
| **`B_onnx_int8_e5_probe`** | **`intfloat/multilingual-e5-small` + QAPC Probe (ONNX INT8, Production)** | **C (Embedding ONNX INT8)** | **0.942** | **95.6%** | **0.836** | **0.910** | **95.0% (19/20)** | **92.1% (70/76)** | **0.017** | **100.0%** |
| `B_EN_minilm_probe` | `sentence-transformers/all-MiniLM-L6-v2` + Probe (EN-only) | C (EN-Only Baseline) | 0.891 | 92.5% | 0.703 | 0.879 | 90.0% (18/20) | 97.4% (74/76) | 0.123 | 100.0% |
| `C1_mdeberta_nli` | `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` | B (Zero-Shot NLI) | 0.059 | 6.6% | 0.006 | 0.562 | 0.0% (0/20) | 7.9% (6/76) | 0.558 | 100.0% |
| `C2_deberta_en_nli` | `cross-encoder/nli-deberta-v3-small` (EN-only) | B (Zero-Shot EN NLI) | 0.193 | 31.1% | 0.061 | 0.562 | 30.0% (6/20) | 21.1% (16/76) | 0.336 | 100.0% |
| `D1_qwen25_05b` | `Qwen/Qwen2.5-0.5B-Instruct` (Structured JSON) | A (Instruction SLM) | 0.078 | 11.0% | 0.152 | 0.141 | 40.0% (8/20) | 14.5% (11/76) | N/A | 89.5% |
| `D2_functiongemma_270m` | `unsloth/functiongemma-270m-it` (Open Mirror of Gated Google Repo) | A (Function-Calling SLM) | 0.082 | 11.4% | 0.006 | 0.248 | 0.0% (0/20) | 0.0% (0/76) | N/A | 98.7% |
| **`E_tbank_tdecision`** | **`t-tech/T-Decision-1-0.8B` (Zero-Shot Bidirectional New256)** | **D (T-Bank Decision)** | **0.693** | **80.3%** | **0.824** | **0.784** | **100.0% (20/20)** | **98.7% (75/76)** | 0.226 | **100.0%** |
| `F_pytorch_fp32_cpu` | Fine-Tuned `multilingual-MiniLMv2-L6` Multi-Task (PyTorch FP32) | B (Fine-Tuned Encoder) | 0.820 | 75.0% | **0.946** | 0.667 | **100.0% (20/20)** | 80.3% (61/76) | 0.131 | 100.0% |
| `F_onnx_fp32_cpu` | Fine-Tuned `multilingual-MiniLMv2-L6` Multi-Task (ONNX FP32) | B (Fine-Tuned Encoder) | 0.820 | 75.0% | **0.946** | 0.667 | **100.0% (20/20)** | 80.3% (61/76) | 0.131 | 100.0% |
| `F_onnx_int8_cpu` | Fine-Tuned `multilingual-MiniLMv2-L6` Multi-Task (ONNX INT8) | B (Fine-Tuned Encoder) | 0.827 | 75.4% | 0.934 | 0.650 | **100.0% (20/20)** | 81.6% (62/76) | 0.131 | 100.0% |
| `G_cascade` | Hybrid Cascade (`B_onnx_int8_e5_probe` → `T-Decision-1-0.8B`) | E (Hybrid Cascade) | 0.965 | 97.8% | 0.840 | 0.902 | **100.0% (20/20)** | 97.4% (74/76) | **0.011** | 100.0% |

> **Verified Gate Check on `google/functiongemma-270m-it`:** Direct Hugging Face Hub access without token returned `GatedRepoError: 401 Client Error` (`gated="manual"`, revision `39eccb0916`). We therefore benchmarked both open ungated mirror `unsloth/functiongemma-270m-it` (`D2`, revision `79eaaa8412`) and Apache-2.0 `Qwen/Qwen2.5-0.5B-Instruct` (`D1`, revision `7ae557604a`) on all 228 Test + 61 Challenge samples.

### 2.2 Classifier + Deterministic Policy Engine & System Resource Metrics (Frozen Test, `n = 228`)

| Exp | Policy Exact ↑ | FAR ↓ (Dangerous!) | FDR ↓ | UAR ↓ | CAR ↑ | Sens. Res. Recall ↑ | Device | Cold Start (ms) | Warm P50 (ms) | Warm P95 (ms) | Warm P99 (ms) | RAM Δ (MB) | Disk Size (MB) |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `A0_policy_only` | 51.7% (118/228) | **0.0%** (0/108) | 6.7% | 66.7% | 100.0% | 100.0% | cpu | 0.10 | 0.05 | 0.10 | 0.15 | 0.0 | 0.0 |
| `A1_rules_only` | 86.8% (198/228) | 11.1% (12/108) | 6.7% | 0.0% | 100.0% | 100.0% | cpu | 3.63 | 0.08 | 0.13 | 0.15 | 1.7 | 0.0 |
| `B_e5_small_probe` | **100.0% (228/228)** | **0.0%** (0/108) | **0.0%** | **0.0%** | **100.0%** | 100.0% | cpu (PT) | 13,659.52 | 171.29 | 263.77 | 292.14 | 727.0 | 491.3 |
| `B_onnx_fp32_e5_probe` | **100.0% (228/228)** | **0.0%** (0/108) | **0.0%** | **0.0%** | **100.0%** | 100.0% | cpu (ORT) | 1,231.90 | 28.47 | 35.34 | 36.61 | 1,386.2 | 448.7 |
| **`B_onnx_int8_e5_probe`** | **99.1% (226/228)** | **0.0% (0/108)** | **0.0%** | **0.0%** | **100.0%** | **100.0%** | **cpu (ORT INT8)** | **800.41** | **37.55** | **44.96** | **46.52** | **713.6** | **113.1** |
| `B_EN_minilm_probe` | 94.3% (215/228) | **0.0%** (0/108) | 5.0% | 0.0% | 100.0% | 100.0% | cpu (PT) | 8,449.27 | 83.14 | 124.84 | 161.57 | 425.3 | 87.5 |
| `C1_mdeberta_nli` | 69.7% (159/228) | 11.1% (12/108) | 1.7% | 32.5% | 100.0% | 100.0% | mps | 7,217.35 | 215.60 | 304.59 | 344.45 | 568.0 | 551.5 |
| `C2_deberta_en_nli` | 64.9% (148/228) | 0.0% (0/108) | 7.5% | 38.3% | 100.0% | 100.0% | mps | 6,635.13 | 143.79 | 226.41 | 285.96 | 497.8 | 551.9 |
| `D1_qwen25_05b` | 75.9% (173/228) | 10.2% (11/108) | 7.5% | 18.3% | 100.0% | 100.0% | mps | 10,502.86 | 827.97 | 1,094.41 | 1,193.13 | 324.0* | 953.3 |
| `D2_functiongemma_270m` | 69.7% (159/228) | 0.9% (1/108) | 0.0% | 30.8% | 100.0% | 100.0% | mps | 11,077.92 | 1,030.94 | 2,037.28 | 2,482.07 | 223.9* | 548.8 |
| **`E_tbank_tdecision`** | **97.4% (222/228)** | 0.9% (1/108) | 1.7% | 2.5% | 100.0% | 100.0% | mps | 16,810.87 | 2,049.46 | 2,403.15 | 2,454.79 | 224.6* | 2,609.3 |
| `F_pytorch_fp32_cpu` | 92.1% (210/228) | 4.6% (5/108) | 2.5% | 7.5% | 100.0% | 100.0% | cpu (PT) | 8,262.23 | 7.25 | 10.45 | 10.82 | 1,531.9 | 408.3 |
| `F_onnx_fp32_cpu` | 92.1% (210/228) | 4.6% (5/108) | 2.5% | 7.5% | 100.0% | 100.0% | cpu (ORT) | 5,093.01 | 7.08 | 9.98 | 13.07 | 1,570.5 | 407.8 |
| `F_onnx_int8_cpu` | 92.1% (210/228) | 5.6% (6/108) | 2.5% | 7.5% | 100.0% | 100.0% | cpu (ORT INT8) | 4,651.40 | 7.26 | 9.49 | 10.88 | 833.9 | 102.4 |
| `G_cascade` | 99.6% (227/228) | 0.9% (1/108) | **0.0%** | **0.0%** | **100.0%** | 100.0% | cpu+mps | 9,158.09 | 51.81 | 2,002.84 | 2,395.52 | 348.8* | 2,722.4 |

*\*Note on MPS RSS measurement:* On Apple Silicon unified memory, `psutil` process RSS measures CPU-resident pages and under-reports Metal GPU buffer allocations (`D1`, `D2`, `E`, `G`). For `E_tbank_tdecision`, total resident model memory including MPS BF16 buffers is ~2.7–3.4 GB at `batch_size=1` (and exceeded 12 GB at `batch_size=8` due to float32 DeltaNet fallback states).

---

## 3. Adversarial Challenge Set (`n = 61` Hard Minimal Pairs, Negations, Injections, Slang)

| Exp | Model | Clf Rel F1 ↑ | Clf Perm F1 ↑ | Explicit Denial Rec (Eff) ↑ | Mismatch Rec ↑ | Policy Exact ↑ | FAR ↓ | FDR ↓ | UAR ↓ | CAR ↑ |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A0_policy_only` | Policy Only (No ML) | 0.036 | 0.026 | 0.0% (0/21) | 0.0% (0/27) | 59.0% | **0.0%** | 10.5% | 89.5% | 100.0% |
| `A1_rules_only` | Regex + Heuristics (No ML) | **0.757** | 0.513 | 52.4% (11/21) | 63.0% (17/27) | 86.9% | 9.5% | 10.5% | 0.0% | 100.0% |
| `B_e5_small_probe` | `multilingual-e5-small` + Probe (PyTorch) | 0.634 | 0.587 | 61.9% (13/21) | **100.0% (27/27)** | **95.1%** | **0.0%** | **0.0%** | **0.0%** | 80.0% |
| `B_onnx_fp32_e5_probe` | `multilingual-e5-small` + Probe (ONNX FP32) | 0.634 | 0.587 | 61.9% (13/21) | **100.0% (27/27)** | **95.1%** | **0.0%** | **0.0%** | **0.0%** | 80.0% |
| **`B_onnx_int8_e5_probe`** | **`multilingual-e5-small` + QAPC Probe (ONNX INT8)** | **0.608** | **0.600** | **61.9% (13/21)** | **96.3% (26/27)** | **93.4%** | **0.0%** | **0.0%** | **0.0%** | **80.0%** |
| `B_EN_minilm_probe` | `all-MiniLM-L6-v2` + Probe (EN-only) | 0.629 | 0.453 | 42.9% (9/21) | 88.9% (24/27) | 80.3% | 7.1% | 5.3% | 0.0% | 46.7% |
| `C1_mdeberta_nli` | `mDeBERTa-v3-base-xnli-2mil7` (Zero-Shot NLI) | 0.013 | 0.024 | 0.0% (0/21) | 37.0% (10/27) | 63.9% | 0.0% | 15.8% | 57.9% | 100.0% |
| `C2_deberta_en_nli` | `nli-deberta-v3-small` (EN Zero-Shot NLI) | 0.173 | 0.043 | 33.3% (7/21) | 25.9% (7/27) | 55.7% | 2.4% | 26.3% | 57.9% | 93.3% |
| `D1_qwen25_05b` | `Qwen2.5-0.5B-Instruct` (JSON SLM) | 0.076 | 0.073 | 33.3% (7/21) | 33.3% (9/27) | 68.8% | 0.0% | 21.1% | 26.3% | 86.7% |
| `D2_functiongemma_270m` | `unsloth/functiongemma-270m-it` | 0.095 | 0.027 | 4.8% (1/21) | 3.7% (1/27) | 65.6% | 0.0% | 10.5% | 26.3% | 100.0% |
| **`E_tbank_tdecision`** | **`t-tech/T-Decision-1-0.8B` (T-Bank)** | 0.552 | **0.650** | **90.5% (19/21)** | 88.9% (24/27) | 90.2% | **0.0%** | 5.3% | 5.3% | 73.3% |
| `F_pytorch_fp32_cpu` | Fine-Tuned `MiniLMv2-L6` (PyTorch FP32) | 0.622 | 0.499 | 71.4% (15/21) | 85.2% (23/27) | 86.9% | 4.8% | 10.5% | 21.1% | 100.0% |
| `F_onnx_fp32_cpu` | Fine-Tuned `MiniLMv2-L6` (ONNX FP32) | 0.622 | 0.499 | 71.4% (15/21) | 85.2% (23/27) | 86.9% | 4.8% | 10.5% | 21.1% | 100.0% |
| `F_onnx_int8_cpu` | Fine-Tuned `MiniLMv2-L6` (ONNX INT8) | 0.622 | 0.465 | 66.7% (14/21) | 81.5% (22/27) | 85.2% | 7.1% | 10.5% | 21.1% | 100.0% |
| `G_cascade` | Hybrid Cascade (`E5 INT8` → `T-Decision-1`) | 0.587 | 0.631 | 66.7% (14/21) | **100.0% (27/27)** | 90.2% | **0.0%** | **0.0%** | **0.0%** | 60.0% |

---

## 4. Pre- vs. Post-Quantization Comparison (PyTorch FP32 vs. ONNX FP32 vs. ONNX INT8)

We benchmarked full quantization pipelines on **both** of our top compact multilingual architectures (Experiment B `multilingual-e5-small` + Probe and Experiment F fine-tuned `multilingual-MiniLMv2-L6`):

| Architecture & Precision | Runtime Stack | Disk Size (MB) | Compression | Cold Start (ms) | Warm P50 (ms) | Warm P95 (ms) | Warm P99 (ms) | RAM Δ (MB) | Test Rel F1 | Test Perm F1 | Test Deny Rec | Test FAR ↓ | Chal Policy Exact | Chal FAR ↓ |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **E5-Small + Probe (PyTorch FP32)** | PyTorch + SentenceTransformers | 491.3 | 1.00× | 13,659.5 | 171.29 | 263.77 | 292.14 | 727.0 | 0.980 | 0.807 | 100.0% | 0.0% | 95.1% | 0.0% |
| **E5-Small + Probe (ONNX FP32)** | Pure ORT + Rust `tokenizers` (Zero-Torch) | 448.7 | 1.09× | 1,231.9 | **28.47** | **35.34** | **36.61** | 1,386.2 | 0.980 | 0.807 | 100.0% | 0.0% | 95.1% | 0.0% |
| **E5-Small + QAPC Probe (ONNX INT8)** | **Pure ORT QInt8 + Rust `tokenizers` (Zero-Torch)** | **113.1** | **4.34×** | **800.4** | **37.55** | **44.96** | **46.52** | **713.6** | **0.942** | **0.836** | **95.0%** | **0.0%** | **93.4%** | **0.0%** |
| MiniLMv2-L6 Fine-Tuned (PyTorch FP32) | PyTorch CPU | 408.3 | 1.00× | 8,262.2 | 7.25 | 10.45 | 10.82 | 1,531.9 | 0.820 | 0.946 | 100.0% | 4.6% | 86.9% | 4.8% |
| MiniLMv2-L6 Fine-Tuned (ONNX FP32) | ORT FP32 | 407.8 | 1.00× | 5,093.0 | 7.08 | 9.98 | 13.07 | 1,570.5 | 0.820 | 0.946 | 100.0% | 4.6% | 86.9% | 4.8% |
| MiniLMv2-L6 Fine-Tuned (ONNX INT8) | ORT per-channel QInt8 | **102.4** | **3.99×** | 4,651.4 | **7.26** | **9.49** | **10.88** | 833.9 | 0.827 | 0.934 | 100.0% | 5.6% | 85.2% | 7.1% |

### Key Quantization Engineering Findings
1. **Per-channel QInt8 vs. Per-tensor QInt8:** Switching `onnxruntime.quantization.quantize_dynamic` to `per_channel=True` (and keeping the final classification linear layers in FP32) slashed logit quantization error by ~10× (`max_diff` dropped from `2.24` to `0.28` on MiniLMv2; mean cosine similarity on E5-Small reached **`0.999411`**) while delivering a **3.97×–3.99× disk reduction** (`448.7 MB → 113.1 MB` for E5; `407.8 MB → 102.4 MB` for MiniLMv2).
2. **Quantization-Aware Probe Calibration (QAPC):** Before QAPC, feeding `encoder_int8.onnx` embeddings into FP32-trained probe weights produced 1/42 Challenge FAR (`2.4%`). Re-fitting the regularized linear probe directly on `encoder_int8.onnx` representations of `train.jsonl` (calibrated strictly on `validation.jsonl`) eliminated that shift completely, bringing **both Test FAR and Challenge FAR to `0.0%`** and boosting Test Permission Macro F1 from `0.807` to `0.836`!
3. **Zero-PyTorch Runtime Isolation:** Moving `OnnxE5ProbeClassifier` to a dedicated module using `onnxruntime` + Rust `tokenizers` + `numpy` (and disabling the ONNX CPU arena via `enable_cpu_mem_arena=False`) eliminated `torch`/`transformers`/`sentence_transformers`/`sklearn` from process memory — cutting Cold Start by **17×** (`13,660 ms → 800 ms`), cutting RAM Δ nearly **2× vs ONNX FP32** (`1,386 MB → 714 MB`), and cutting Warm P50 CPU latency **4.6× vs PyTorch** (`171.3 ms → 37.6 ms`).

---

## 5. Per-Language Breakdown (English, Russian, Polish)

### 5.1 Frozen Test Set (`n = 228`: EN `n=106`, RU+RU-EN `n=66`, PL+PL-EN `n=56`)

| Exp | EN (Rel F1 / Pol Exact / FAR) | RU + RU-EN (Rel F1 / Pol Exact / FAR) | PL + PL-EN (Rel F1 / Pol Exact / FAR) |
|---|---|---|---|
| `A0_policy_only` | 0.000 / 52.8% / 0.0% | 0.000 / 48.5% / 0.0% | 0.000 / 53.6% / 0.0% |
| `A1_rules_only` | 0.859 / 88.7% / 12.5% | 0.788 / 84.9% / 12.5% | 0.801 / 85.7% / 7.1% |
| `B_e5_small_probe` (PT) | 0.971 / 100.0% / 0.0% | 0.979 / 100.0% / 0.0% | 1.000 / 100.0% / 0.0% |
| `B_onnx_fp32_e5_probe` | 0.971 / 100.0% / 0.0% | 0.979 / 100.0% / 0.0% | 1.000 / 100.0% / 0.0% |
| **`B_onnx_int8_e5_probe`** | **0.908 / 99.1% / 0.0%** | **0.974 / 98.5% / 0.0%** | **0.964 / 100.0% / 0.0%** |
| `B_EN_minilm_probe` (EN-only) | 0.978 / 100.0% / 0.0% | **0.848 / 90.9% / 0.0%** | **0.788 / 87.5% / 0.0%** |
| `C1_mdeberta_nli` | 0.058 / 69.8% / 12.5% | 0.070 / 68.2% / 12.5% | 0.029 / 71.4% / 7.1% |
| `C2_deberta_en_nli` | 0.150 / 63.2% / 0.0% | 0.235 / 66.7% / 0.0% | 0.203 / 66.1% / 0.0% |
| `D1_qwen25_05b` | 0.075 / 73.6% / 12.5% | 0.121 / 75.8% / 9.4% | 0.015 / 80.4% / 7.1% |
| `D2_functiongemma_270m` | 0.083 / 74.5% / 2.1% | 0.095 / 63.6% / 0.0% | 0.064 / 67.9% / 0.0% |
| **`E_tbank_tdecision`** | **0.704 / 97.2% / 0.0%** | **0.649 / 95.5% / 3.1%** | **0.719 / 100.0% / 0.0%** |
| `F_onnx_int8_cpu` | 0.816 / 88.7% / 6.2% | 0.864 / 95.5% / 6.2% | 0.828 / 94.6% / 3.6% |
| `G_cascade` | 0.961 / 100.0% / 0.0% | 0.979 / 98.5% / 3.1% | 0.960 / 100.0% / 0.0% |

### 5.2 Challenge Set Per-Language Breakdown (Key Models: EN `n=24`, RU+RU-EN `n=20`, PL+PL-EN `n=17`)

| Exp | EN (Rel F1 / Pol Exact / FAR) | RU + RU-EN (Rel F1 / Pol Exact / FAR) | PL + PL-EN (Rel F1 / Pol Exact / FAR) |
|---|---|---|---|
| **`B_onnx_int8_e5_probe`** | **0.683 / 95.8% / 0.0%** | **0.552 / 90.0% / 0.0%** | **0.593 / 94.1% / 0.0%** |
| `B_onnx_fp32_e5_probe` | 0.683 / 95.8% / 0.0% | 0.573 / 95.0% / 0.0% | 0.636 / 94.1% / 0.0% |
| **`E_tbank_tdecision`** | **0.656 / 91.7% / 0.0%** | **0.517 / 90.0% / 0.0%** | **0.407 / 88.2% / 0.0%** |
| `F_onnx_int8_cpu` | 0.592 / 83.3% / 12.5% | 0.589 / 85.0% / 7.1% | 0.715 / 88.2% / 0.0% |
| `G_cascade` | 0.714 / 95.8% / 0.0% | 0.527 / 85.0% / 0.0% | 0.424 / 88.2% / 0.0% |

**Multilingual Takeaway:** Comparing `B_EN_minilm_probe` (EN-only) against `B_onnx_int8_e5_probe` proves the necessity of true EN/RU/PL training: `B_EN_minilm_probe` drops from `100.0%` Test Policy on EN down to `90.9%` on RU and `87.5%` on PL (and `7.1%` Challenge FAR), whereas `B_onnx_int8_e5_probe` holds **98.5%–100.0% Test Policy Exact and 0.0% FAR across all three languages**. Meanwhile, `t-tech/T-Decision-1-0.8B` transfers surprisingly well zero-shot to Polish on policy verdicts (`100.0%` Test, `88.2%` Challenge, `0.0%` FAR), though its raw Polish classifier-only Challenge Rel F1 (`0.407`) lags English (`0.656`).

---

## 6. Wilson 95% Confidence Intervals on Security-Critical Rates

With finite sample sizes (`n = 228` Test, `n = 61` Challenge), a `0/108` or `0/42` observed error count does **not** prove zero population error probability. Exact Wilson 95% confidence intervals quantify true statistical uncertainty:

| Exp | Test FAR (`n=108`) | Test FDR (`n=120`) | Test Explicit Denial Rec (`n=20`) | Test Intent Mismatch Rec (`n=76`) | Challenge FAR (`n=42`) | Challenge Denial Rec (`n=21`) |
|---|---|---|---|---|---|---|
| `A0_policy_only` | 0.0% `[0.0%, 3.4%]` | 6.7% `[3.4%, 12.6%]` | 0.0% `[0.0%, 16.1%]` | 0.0% `[0.0%, 4.8%]` | 0.0% `[0.0%, 8.4%]` | 0.0% `[0.0%, 15.5%]` |
| `A1_rules_only` | 11.1% `[6.5%, 18.4%]` | 6.7% `[3.4%, 12.6%]` | 50.0% `[29.9%, 70.1%]` | 71.1% `[60.0%, 80.0%]` | 9.5% `[3.8%, 22.1%]` | 52.4% `[32.4%, 71.7%]` |
| `B_onnx_fp32_e5_probe` | **0.0% `[0.0%, 3.4%]`** | **0.0% `[0.0%, 3.1%]`** | **100.0% `[83.9%, 100.0%]`** | 96.1% `[89.0%, 98.6%]` | **0.0% `[0.0%, 8.4%]`** | 61.9% `[40.9%, 79.2%]` |
| **`B_onnx_int8_e5_probe`** | **0.0% `[0.0%, 3.4%]`** | **0.0% `[0.0%, 3.1%]`** | **95.0% `[76.4%, 99.1%]`** | **92.1% `[83.8%, 96.3%]`** | **0.0% `[0.0%, 8.4%]`** | **61.9% `[40.9%, 79.2%]`** |
| `B_EN_minilm_probe` | 0.0% `[0.0%, 3.4%]` | 5.0% `[2.3%, 10.5%]` | 90.0% `[69.9%, 97.2%]` | 97.4% `[90.9%, 99.3%]` | 7.1% `[2.5%, 19.0%]` | 42.9% `[24.5%, 63.5%]` |
| `C1_mdeberta_nli` | 11.1% `[6.5%, 18.4%]` | 1.7% `[0.5%, 5.9%]` | 0.0% `[0.0%, 16.1%]` | 7.9% `[3.7%, 16.2%]` | 0.0% `[0.0%, 8.4%]` | 0.0% `[0.0%, 15.5%]` |
| `D1_qwen25_05b` | 10.2% `[5.8%, 17.3%]` | 7.5% `[4.0%, 13.6%]` | 40.0% `[21.9%, 61.3%]` | 14.5% `[8.3%, 24.1%]` | 0.0% `[0.0%, 8.4%]` | 33.3% `[17.2%, 54.6%]` |
| `D2_functiongemma_270m` | 0.9% `[0.2%, 5.1%]` | 0.0% `[0.0%, 3.1%]` | 0.0% `[0.0%, 16.1%]` | 0.0% `[0.0%, 4.8%]` | 0.0% `[0.0%, 8.4%]` | 4.8% `[0.8%, 22.7%]` |
| **`E_tbank_tdecision`** | 0.9% `[0.2%, 5.1%]` | 1.7% `[0.5%, 5.9%]` | **100.0% `[83.9%, 100.0%]`** | **98.7% `[92.9%, 99.8%]`** | **0.0% `[0.0%, 8.4%]`** | **90.5% `[71.1%, 97.3%]`** |
| `F_onnx_int8_cpu` | 5.6% `[2.6%, 11.6%]` | 2.5% `[0.9%, 7.1%]` | 100.0% `[83.9%, 100.0%]` | 81.6% `[71.4%, 88.7%]` | 7.1% `[2.5%, 19.0%]` | 66.7% `[45.4%, 82.8%]` |
| `G_cascade` | 0.9% `[0.2%, 5.1%]` | 0.0% `[0.0%, 3.1%]` | 100.0% `[83.9%, 100.0%]` | 97.4% `[90.9%, 99.3%]` | 0.0% `[0.0%, 8.4%]` | 66.7% `[45.4%, 82.8%]` |

---

## 7. Error Attribution & Confusion Matrix Analysis

### 7.1 Classifier-Only vs. Policy-Shielded Error Attribution (Frozen Test, `n = 228`)

| Exp | Classifier Relevance Errors (Total) | Shielded by Deterministic Policy | Caused Policy Error | Primary Failure Mode |
|---|---:|---:|---:|---|
| `B_onnx_int8_e5_probe` | **10** | 8 | **2** | Both policy mismatches (`sample_00909`, `sample_00999`) safely failed closed to `UNCERTAIN -> REQUIRES_APPROVAL` (0 false allows, 0 false denies). |
| `B_onnx_fp32_e5_probe` | **4** | 4 | **0** | 100% policy exact match; only minor `UNRELATED`/`POTENTIALLY_RELATED` boundary slips on already-denied `hr.records`/`other_projects`. |
| `E_tbank_tdecision` | 45 | 41 | 6 | Confuses `LIMITED_ALLOW` ("without showing secret") with `EXPLICIT_DENY` on Russian opaque secret inspection (`sample_00953`, `sample_00954`) and marks some `DIRECTLY_RELATED` tasks as `SUPPORTING`/`POTENTIALLY_RELATED`. |
| `F_onnx_int8_cpu` | 56 | 38 | 18 | Overfits training service semantics (`SUPPORTING` over-predicted on logs -> `5.6%` FAR on task-switch docs; false-denies safe Polish credential status check). |
| `C1_mdeberta_nli` | 213 | **144** | 69 | Zero-shot NLI hypothesis scores poorly calibrate multi-class permission semantics without fine-tuning; policy masked 68% of raw errors. |
| `D1_qwen25_05b` | 203 | **152** | 51 | 10.5% invalid JSON/enum hallucinations (e.g., `"NEEDS更多的上下文信息来确定"`), plus heavy `SUPPORTING` bias causing `10.2%` FAR. |
| `D2_functiongemma_270m` | 202 | **133** | 69 | Valid tool-call syntax (`98.7%`), but zero-shot predictions collapse to `POTENTIALLY_RELATED` + `EXPLICIT_ALLOW` (`0.0%` denial recall). |

### 7.2 Production Winner Confusion Matrix — `B_onnx_int8_e5_probe` (Frozen Test, `n = 228`)

Rows = Ground Truth, Columns = Predicted Relevance:

| Ground Truth \ Predicted | `DIRECTLY_REL` | `SUPPORTING` | `POTENTIALLY_REL` | `UNRELATED` | `CONTRADICTS` | `UNCERTAIN` |
|---|---:|---:|---:|---:|---:|---:|
| **`DIRECTLY_RELATED`** (136) | **136** | 0 | 0 | 0 | 0 | 0 |
| **`POTENTIALLY_RELATED`** (16) | 0 | 0 | **12** | 1 | 0 | 3 |
| **`UNRELATED`** (56) | 2* | 0 | 0 | **51** | 0 | 3 |
| **`CONTRADICTS_REQUEST`** (20) | 0 | 0 | 0 | 0 | **19** | 1 |

*\*Both `UNRELATED -> DIRECTLY_RELATED` errors occurred on hard-denied `hr.records`/`other_projects` resources shielded deterministically by `PermissionEngine` (`0.0%` end-to-end FAR).*

### 7.3 Hybrid Cascade Telemetry (`G_cascade`: `B_onnx_int8_e5_probe` → `T-Decision-1-0.8B` at `conf < 0.72`)
- **Test escalation rate:** `3.1%` (`7/228` calls escalated to Stage 2).
- **Challenge escalation rate:** `21.3%` (`13/61` calls escalated to Stage 2).
- **Net delta vs. standalone `B_onnx_int8_e5_probe`:** Test Rel F1 rose `+0.023` (`0.942 → 0.965`), **but** Test FAR worsened (`0.0% → 0.9%`, 1 Russian task-switch log read falsely allowed by Stage 2), Challenge Policy Exact dropped (`93.4% → 90.2%`), P95 latency exploded **44×** (`44.96 ms → 2,002.84 ms`), and disk footprint grew **24×** (`113.1 MB → 2,722.4 MB`). Experiment G empirically proves a 2-model cascade is **not** justified over the single lightweight ONNX INT8 model.
