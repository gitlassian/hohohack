# SafeShip — Model Shortlist & Experimental Plan

From the 35 verified models in `research/MODEL_LONGLIST.md`, we filtered out models with hard disqualifiers (non-commercial licenses like `cc-by-nc-4.0`, archived repos, missing RU/PL support unless retained purely as an EN-only diagnostic baseline, or >1.5B parameter footprints) and selected **8 models** spanning every architectural family (A–E) for **real local benchmarking** on Apple M4 (16 GiB RAM).

## Shortlisted Candidates (8 Models)

| # | Model ID | Family | Params | License | Open? | EN/RU/PL | Role in Experiments |
|---|---|---|---:|---|---|---|---|
| 1 | `intfloat/multilingual-e5-small` + Calibrated Probe | C (Embedding + Linear/MLP) | 117.7M | MIT | Open | EN, RU, PL | **Experiment B** (fast multilingual embedding + calibrated classifier head; also lightweight fallback candidate) |
| 2 | `sentence-transformers/all-MiniLM-L6-v2` + Probe | C (Embedding baseline) | 22.7M | Apache-2.0 | Open (pre-cached) | EN only | **Experiment B-EN** (ultra-lightweight reference; empirically demonstrates EN-only degradation on RU/PL) |
| 3 | `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` | B (Zero-Shot NLI Cross-Encoder) | 278.8M | MIT | Open | EN, RU, PL | **Experiment C1** (zero-shot multilingual pair NLI without task fine-tuning) |
| 4 | `cross-encoder/nli-deberta-v3-small` | B (EN-only NLI Cross-Encoder) | 141.9M | Apache-2.0 | Open (pre-cached) | EN only | **Experiment C2** (EN-only zero-shot pair NLI diagnostic baseline) |
| 5 | `google/functiongemma-270m-it` (or open SLM `Qwen/Qwen2.5-0.5B-Instruct`) | A (Small Function-Calling / Instruction SLM) | 268M / 494M | Gemma / Apache-2.0 | `functiongemma` manual-gated (`onnx-community` mirror); `Qwen2.5-0.5B` Open | EN / EN+RU | **Experiment D** (structured JSON/function-calling SLM vs encoder paradigms) |
| 6 | **`t-tech/T-Decision-1-0.8B`** | D / T-Bank Decision Model | 1,107M (1.01B text) | Apache-2.0 | Open (pre-cached) | RU, EN (+ PL tested locally!) | **Experiment E** (mandatory T-Bank zero-shot single-pass calibrated classifier) |
| 7 | **Fine-tuned `MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`** (Multi-Task Pair Classifier → ONNX FP32 & INT8) | B (Fine-Tuned Compact Encoder) | 107.0M (~11M non-emb) | MIT | Open | EN, RU, PL | **Experiment F** (task-specific fine-tuned compact multilingual encoder exported to ONNX FP32 + INT8 dynamic quantization!) |
| 8 | **Hybrid Cascade:** Deterministic Policy → Fine-Tuned ONNX INT8 Encoder → `t-tech/T-Decision-1-0.8B` (uncertain only) → Human | E (Hybrid Cascade) | 107M + optional 1.01B | MIT + Apache-2.0 | Open | EN, RU, PL | **Experiment G** (evaluates whether a Tier-2 ML model improves accuracy/FAR enough to justify added RAM & latency) |

## Evaluation Protocol (Strict Anti-Leakage Discipline)

1. All models are evaluated on the **exact same frozen `datasets/test.jsonl` (n=228)** and **independent `datasets/challenge.jsonl` (n=61)**.
2. All training (`Experiment B`, `Experiment F`) uses **only `datasets/train.jsonl` (n=676)**; all threshold calibration & early stopping uses **only `datasets/validation.jsonl` (n=120)**.
3. Every model is evaluated **both standalone (Classifier-only)** and **coupled with deterministic `PermissionEngine` (Classifier + Policy)**, reporting:
   - Relevance Macro F1 & Accuracy
   - Permission Language Macro F1 & Explicit Denial Recall
   - Intent Mismatch Recall & Sensitive Resource Recall
   - End-to-End Policy False Allow Rate (FAR), False Deny Rate (FDR), Unnecessary Approval Rate (UAR), Correct Approval Rate (CAR)
   - Wilson 95% confidence intervals on key rates
   - Expected Calibration Error (ECE) where probabilities are available
   - Structured Output Validity (%)
   - Cold start, Warm P50 / P95 / P99 latency (ms), Peak Resident RAM delta (MB), Model weight size (MB).
