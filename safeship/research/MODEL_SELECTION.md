# SafeShip — Final Model Selection & Architecture Decision Record

**Decision Date:** 2026-12-12<br>
**Evidence Base:** `research/model_results.json` and `research/MODEL_BENCHMARKS.md` (15 locally measured configurations across Experiments A0–G on Apple M4)

---

## 1. Executive Decision: Production Runtime Model

SafeShip selects **one single, ultra-lightweight, zero-PyTorch CPU classifier** for its default production runtime (`ml/runtime/loader.py`, `mode="onnx_int8"`):

> **Production Winner:** **`intfloat/multilingual-e5-small` (per-channel ONNX Runtime INT8) + Quantization-Aware Calibrated Linear Probe (`OnnxE5ProbeClassifier`)**<br>
> **Artifact Directory:** `ml/artifacts/e5_small_probe/` (`encoder_int8.onnx` + `probe_weights_int8.npz` + local Rust `tokenizer/tokenizer.json`)

| Requirement | Target | Measured (`B_onnx_int8_e5_probe`) | Verdict |
|---|---|---:|---|
| License & Openness | Commercial-friendly, ungated | MIT (`intfloat/multilingual-e5-small`), ungated | **PASS** |
| Multilingual Coverage | EN, RU, PL (+ code-switching) | Test Policy: EN **99.1%**, RU **98.5%**, PL **100.0%** (0.0% FAR in all 3) | **PASS** |
| Safety — False Allow Rate (FAR) | Minimize (0% target) | **0.0%** Test (`0/108`, 95% CI `[0.0%, 3.4%]`) & **0.0%** Challenge (`0/42`, `[0.0%, 8.4%]`) | **PASS** |
| Developer Friction (FDR / UAR) | Minimal false blocks | **0.0% FDR**, **0.0% UAR** on both Test & Challenge | **PASS** |
| Classifier-Only Quality | Strong unmasked F1 & ECE | Test Rel F1 **0.942**, Perm F1 **0.836**, Intent F1 **0.910**, **ECE₁₀ = 0.017** | **PASS** |
| Structured Output Validity | 100% deterministic schema | **100.0%** (zero text generation; pure classification heads) | **PASS** |
| CPU Latency (No GPU Required) | `< 50 ms` warm | **37.55 ms P50**, **44.96 ms P95**, **46.52 ms P99** (CPU-only) | **PASS** |
| Model Weight Size on Disk | `<= 500 MB` | **113.06 MB** (`112.89 MB` INT8 encoder + `0.17 MB` probe; **3.97×** smaller than FP32) | **PASS** |
| Peak Resident RAM Δ | `< 1 GB` | **713.59 MB** (CPU-only; **zero `torch`/`transformers`/`sklearn` imported!**) | **PASS** |
| Cold Start & Offline Mode | Fast, 100% offline | **800.41 ms** cold start (17× faster than PyTorch); zero network calls | **PASS** |
| Fail-Closed Safety | Safe outage/timeout handling | Verified via `benchmarks/model/test_ml_adapters.py` (Demo 8 & timeout tests) | **PASS** |

---

## 2. Why `OnnxE5ProbeClassifier` Beat Every Alternative (Evidence-Based Analysis)

### 2.1 Why Frozen Contrastive Multilingual E5 + Linear Probe Beat End-to-End Fine-Tuning (`Experiment F`)
Before benchmarking, fine-tuning a 6-layer NLI encoder (`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`, Experiment F) was our hypothesized front-runner. Real domain-disjoint evaluation proved otherwise:
- Experiment F (`F_onnx_int8_cpu`) was blazingly fast (**7.26 ms P50**, **102.35 MB**) and reached `0.934` Test Permission F1, **but** updating all 6 transformer layers on 676 samples from 9 training services shifted internal representations enough to hurt unseen ShopFast services (`payments`, `authentication`, `orders`): Test Rel F1 fell to **0.827**, Test FAR climbed to **5.6% (`6/108`)**, Challenge FAR climbed to **7.1% (`3/42`)**, and FDR/UAR created false blocks (`2.5%` Test FDR, `10.5%` Challenge FDR, `21.1%` Challenge UAR).
- By contrast, `intfloat/multilingual-e5-small` was pretrained contrastively on >1B multilingual pairs across 100 languages. Freezing its 12-layer encoder and training only a strongly regularized, temperature-calibrated linear probe on `[u, a, |u-a|, u*a, cos(u,a), pair]` preserved domain-invariant cross-lingual semantics — achieving **0.942 Test Rel F1, 99.1% Test Policy Exact, 93.4% Challenge Policy Exact, 0.0% FAR, 0.0% FDR, and 0.0% UAR** across unseen ShopFast services!
- Adding **Quantization-Aware Probe Calibration (QAPC)** — fitting the NumPy linear probe directly on `encoder_int8.onnx` outputs of `train.jsonl` and calibrating on `validation.jsonl` — eliminated the subtle FP32→INT8 boundary shift and pushed Challenge FAR from `2.4%` down to **`0.0%`**.

### 2.2 Honest Assessment of T-Bank's `t-tech/T-Decision-1-0.8B` (Experiment E) & Cascade (Experiment G)
`t-tech/T-Decision-1-0.8B` was **decisively the best zero-shot model in our entire benchmark**:
- Using T-Tech's exact official bidirectional `chat_template.jinja` + `new256-profile.json` single-pass logprob protocol with **zero task fine-tuning**, it achieved **97.4% Test Policy Exact**, **90.2% Challenge Policy Exact**, **0.0% Challenge FAR**, **100.0% Test Explicit Denial Recall**, and the **highest Challenge Explicit Denial Recall of any tested model (`90.5%`, 19/21)** — even transferring strongly to Polish (`100.0%` Test Policy Exact, `88.2%` Challenge Policy Exact, `0.0%` FAR).
- **Why it is NOT chosen as SafeShip's default production runtime (nor as a default cascade):**
  1. **Footprint:** `2,609.29 MB` on disk in BF16 (1.11B params; even GGUF `Q4_K_M` is ~978 MB), exceeding SafeShip's `<=500 MB` / `<=500M` local daemon envelope by >2–5×.
  2. **Latency & Hardware Requirements:** Because Qwen3.5's 18 Gated DeltaNet layers fall back to reference PyTorch on macOS/CPU (no `causal_conv1d` / `flash-linear-attention` CUDA kernels), 3 single-pass calls took **2,049.46 ms P50** on M4 MPS (>6,200 ms per pass on CPU) — **55× slower** than `B_onnx_int8_e5_probe` (`37.55 ms` CPU). Batching (`batch_size >= 4`) also spiked unified RAM past 12 GB on a 16 GiB MacBook.
  3. **Cascade (`Experiment G`) failed cost-benefit:** Escalating uncertain Stage 1 samples (`3.1%` Test, `21.3%` Challenge) to `T-Decision-1-0.8B` slightly *increased* Test FAR (`0.0% → 0.9%`), *decreased* Challenge Policy Exact (`93.4% → 90.2%`), inflated P95 latency **44×** (`44.96 ms → 2,002.84 ms`), and increased disk footprint **24×** (`113.1 MB → 2,722.4 MB`).
- **Where `t-tech/T-Decision-1-0.8B` excels:** As an **optional enterprise/server-side zero-shot verifier** (when a CUDA GPU running SGLang/vLLM is available and new policy classes must be added zero-shot without retraining a probe). It remains cleanly accessible via `load_production_classifier("tbank")` strictly on opt-in, never imported or loaded in default runtime.

### 2.3 Why Zero-Shot NLI (C1/C2), Small SLMs (D1/D2), EN-Only Models (B-EN), and Rules-Only (A0/A1) Were Rejected
- **Deterministic Rules Only (`A0`, `A1`):** Fail-closed Policy Only (`A0`) has `66.7%` Test UAR and `89.5%` Challenge UAR (unusable friction); regex heuristics (`A1`) suffer **11.1% Test FAR**, **9.5% Challenge FAR**, and substring bugs like Russian `"обезличенную"` triggering `"без"` (`6.7%–10.5%` FDR).
- **EN-Only Embeddings (`B_EN_minilm_probe`):** Drops sharply on Russian (`90.9%` Test Policy) and Polish (`87.5%` Test Policy) and leaks **7.1% Challenge FAR** (`42.9%` denial recall).
- **Zero-Shot NLI Cross-Encoders (`C1_mdeberta_nli`, `C2_deberta_en_nli`):** Cannot calibrate nuanced 6-way relevance and 7-way permission taxonomies zero-shot (`0.059` / `0.193` Test Rel F1, `144–216 ms` P50 even on MPS).
- **Small Generative / Function-Calling SLMs (`D1_qwen25_05b`, `D2_functiongemma_270m`):** Official `google/functiongemma-270m-it` is manually gated (**HTTP 401 `GatedRepoError`**). Open `Qwen2.5-0.5B-Instruct` had only **89.5% Structured Output Validity** (hallucinating mixed-language invalid labels), `0.078` Rel F1, **10.2% Test FAR**, and **828 ms P50**; open mirror `unsloth/functiongemma-270m-it` achieved `98.7%` syntax validity but collapsed to `0.0%` denial recall and **1,031 ms P50 (2,037 ms P95)**.

---

## 3. Production Runtime Architecture & Isolation Guarantees

1. **Single Specialized Local Classifier by Default:** `load_production_classifier("onnx_int8")` instantiates **only** `OnnxE5ProbeClassifier` (`ml/classifiers/onnx_e5_probe.py`).
2. **Zero Heavyweight Framework Leakage:** Verified by `benchmarks/model/test_ml_adapters.py`: after `load_production_classifier("onnx_int8")`, none of `torch`, `transformers`, `sentence_transformers`, or `sklearn` are present in `sys.modules`. Only `onnxruntime`, Rust `tokenizers`, and `numpy` load into RAM.
3. **Zero Multi-Model Cascade & Zero Text Generation:** Every decision is produced in a single batched ONNX INT8 CPU pass (`[query, passage, pair]`) followed by three deterministic NumPy matrix multiplications (`relevance`, `permission_language`, `intent`).
4. **Lightweight Alternative / Fallback Modes (Opt-In Only):**
   - `mode="minilm_onnx_int8"`: Ultra-low-latency (`7.26 ms` P50, `102.35 MB`) fine-tuned MiniLMv2 ONNX INT8 option for CPU-constrained environments that accept higher FAR (`5.6%`) or rely on stricter deterministic policy rules.
   - `mode="onnx_fp32"`: Unquantized ONNX FP32 E5 probe (`28.47 ms` P50, `100.0%` Test Policy, `95.1%` Challenge Policy, `0.0%` FAR) for high-RAM developer workstations (`448.7 MB` disk, `1,386 MB` RAM Δ).
   - `mode="unavailable"`: Explicit fail-closed outage mode (`CLASSIFIER_UNAVAILABLE -> REQUIRES_APPROVAL`) for Demo 8 testing and resilience verification.
   - All other benchmarked models (`C1`, `C2`, `D1`, `D2`, `E`, `G`) remain strictly research baselines and are **never imported or loaded** by `safeship start`.

---

## 4. Exact Reproduction Commands

All training, ONNX export, quantization, verification, and benchmark artifacts are fully reproducible from `safeship/` using the isolated virtual environment:

```bash
# 1. Train Experiment B & B-EN calibrated embedding probes (train.jsonl only; calibrated on validation.jsonl)
.venv/bin/python -m ml.training.train_probes --seed 20261212

# 2. Export multilingual-e5-small to ONNX FP32 & per-channel ONNX INT8 (113.06 MB) + verify parity
.venv/bin/python -m ml.export.export_e5_onnx --artifact-dir ml/artifacts/e5_small_probe --val-path datasets/validation.jsonl

# 3. Run Quantization-Aware Probe Calibration (QAPC) strictly on train.jsonl / validation.jsonl
.venv/bin/python -m ml.training.train_e5_int8_probe

# 4. (Research Baseline F) Fine-tune multilingual-MiniLMv2-L6 multi-task encoder & export ONNX FP32/INT8
.venv/bin/python -m ml.training.train_encoder --backbone MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli --epochs 14 --encoder-lr 8e-5 --head-lr 6e-4 --seed 20261212
.venv/bin/python -m ml.export.export_onnx --artifact-dir ml/artifacts/safeship_minilm_multitask --val-path datasets/validation.jsonl

# 5. Verify zero-PyTorch isolation, multilingual enforcement, timeout, and Demo 8 fail-closed tests
.venv/bin/python -m benchmarks.model.test_ml_adapters

# 6. Reproduce full A–G benchmark suite & isolated subprocess resource profiling
.venv/bin/python -m benchmarks.model.run_benchmarks --output research/model_results.json
```
