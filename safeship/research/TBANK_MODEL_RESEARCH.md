# T-Bank / T-Tech / Tinkoff AI — Open-Source Model Research Report

**Audit Date:** 2026-12-12<br>
**Primary Sources Verified Directly:** Hugging Face API (`t-tech`, `t-bank-ai`), raw `config.json`, `README.md`, `LICENSE`, `new256-profile.json`, `chat_template.jinja`, `t-tech/t-decision-1-leaderboard`, GitHub (`tinkoff-ai`, `Tinkoff`, `voicekit-team`, `turbo-llm`, `corl-team`), arXiv, and Habr author publications.

---

## 1. Executive Verdict

The hypothesis that T-Bank / T-Tech publishes a competitive modern classification model turned out to be **substantively confirmed — with an important engineering caveat on footprint**:

1. **Yes — T-Tech released a purpose-built decision/classification family on 2026-11-30: `t-tech/T-Decision-1-*` (`0.8B`, `2B`, `4B`, `9B`, `27B`, Apache-2.0, ungated).**<br>
   Its smallest member, **`t-tech/T-Decision-1-0.8B`**, uses a modified `Qwen3.5-0.8B` architecture with **bidirectional full-attention** (`is_causal: false`) trained for **single-pass calibrated zero-shot classification** (`choice`, `noul`, `score`) over 256 single-token option labels (`new256-profile.json`) without autoregressive text generation. On published benchmarks it achieves `BFCL native 92.74`, `CLINC150+OOS 92.39`, `When2Call 85.62`, `TERRa (RU NLI) 85.99`, and calibrated `ECE₁₀ = 3.34`.
2. **However, T-Bank has NOT published a `<=500M` / `<=500MB` multilingual encoder, embedding model, reranker, or prompt-injection guard.**<br>
   - `t-tech/T-Decision-1-0.8B` has **1.11B total parameters** (1.01B text GGUF; ~509M in untied 248,320-vocab embeddings + LM head alone), weighing **2.72 GB (BF16)** or **977.7 MB (`Q4_K_M` GGUF)** — roughly **2× SafeShip's `<=500M` / `<=500MB` preferred target**, and Polish (`pl`) was not officially evaluated by T-Tech.
   - Legacy 2022 `t-bank-ai/*` BERT/RoBERTa classifiers (`response-quality-classifier-tiny`, `-base`, `-large`, `response-toxicity-classifier-base`) are **Russian-only chit-chat dialogue classifiers** (no English, no Polish, unsuitable for coding-agent authorization).
   - `T-lite-it-2.1` (8.19B), `T-pro-it-2.1` (32.76B), and `T-Search` (35.95B MoE) are far too large for a `<50ms` local developer gateway.
3. **Clear attribution boundary:** `ai-forever/FRIDA` and `FRIDA-Decisions` are published by **Sber AI (`ai-forever`)**, `cointegrated/rubert-tiny2` by **David Dale**, and `DeepPavlov/rubert-base-cased` by **DeepPavlov (MIPT)** — none of these are T-Bank models.

**Bottom line:** `t-tech/T-Decision-1-0.8B` is a **first-class T-Bank candidate** that we locally benchmark head-to-head against `<=300M` multilingual encoders and embeddings in `research/MODEL_BENCHMARKS.md`, both standalone (Experiment E) and as an optional Tier-2 escalation verifier in a hybrid cascade (Experiment G).

---

## 2. Official Hugging Face & GitHub Inventory Audited

| Organization | Platform | Inventory Count | Active Scope |
|---|---|---:|---|
| [`t-tech`](https://huggingface.co/t-tech) | Hugging Face | 40 models, 14 datasets, 3 Spaces | Official T-Bank / T-Technologies releases (Dec 2024 – Dec 2026) |
| [`t-bank-ai`](https://huggingface.co/t-bank-ai) | Hugging Face | 6 models, 1 dataset | Legacy Tinkoff AI 2022 Russian dialogue/toxicity models |
| `Tinkoff`, `tinkoff-ai`, `t-bank`, `tbank-ai` | Hugging Face | 0 models | Verified empty / renamed |
| [`tinkoff-ai`](https://github.com/tinkoff-ai) | GitHub | 19 repos | Research code (`etna`, `CORL`, `palbert` code only — no weights) |
| [`turbo-llm`](https://github.com/turbo-llm) | GitHub | 3 repos | `turbo-alignment`, `t-search-harness` |
| [`voicekit-team`](https://github.com/voicekit-team) | GitHub | 1 repo | `T-one` Russian streaming telephony ASR |

---

## 3. Detailed Evaluation of Every T-Bank / T-Tech Model Family

### 3.1 `t-tech/T-Decision-1-*` (Nov 30, 2026 — Primary Relevant Family)

| Model Identifier | Publisher | Release / Revision | Params | Architecture | Training Objective | Languages | Context (Max / Tested) | License | Disk Size | CPU / Apple Silicon | Quantization / ONNX | Fine-Tuning Needed? |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `t-tech/T-Decision-1-0.8B` (+ `-FP8`, `-GGUF`) | `t-tech` | 2026-11-30 / `be5003f1` | 1,107M total / 1,007M text GGUF | `Qwen3_5ForConditionalGeneration` (24L: 18 causal Gated DeltaNet + 6 bidirectional full-attn, `is_causal: false`) | Cross-entropy + Brier calibration over 256 option tokens (`LargeMix`, 10.24M instances) | RU, EN (official); PL via Qwen3.5 base (untested by authors) | 262,144 / 32,768 | Apache-2.0 (ungated) | BF16: 2.72 GB; GGUF `Q4_K_M`: 977.7 MB; `Q8_0`: 1.32 GB | Yes (`PyTorch CPU/MPS`, `llama.cpp` Metal/CPU) | Official GGUF Q4/Q5/Q6/Q8 + FP8; **no official ONNX** (hybrid DeltaNet) | **No** (zero-shot calibrated probabilities out of box) |
| `t-tech/T-Decision-1-2B` | `t-tech` | 2026-11-30 / `915165d7` | 2.72B / 2.39B text | `Qwen3.5-2B` bidirectional hybrid | Same | RU, EN | 262k / 32k | Apache-2.0 | BF16: 6.46 GB; Q4_K_M: 2.17 GB | Heavy on CPU; feasible on M-series GPU | Official GGUF + FP8 | No |
| `t-tech/T-Decision-1-4B` / `9B` / `27B` | `t-tech` | 2026-11-30 | 5.17B / 9.41B / 27.36B | `Qwen3.5-4B/9B`, `Qwen3.8-27B` | Same | RU, EN | 262k / 32k | Apache-2.0 | 11.6 GB – 54.7 GB BF16 | Too large for lightweight local gateway | Official GGUF + FP8 | No |

**Published Benchmarks for `t-tech/T-Decision-1-0.8B` (Primary Source: Model Card & `t-tech/t-decision-1-leaderboard`):**
- **T Decision Index:** EN **66.81**, RU **56.47**, Microsoft Public **67.31**, Jev Public **55.28**.
- **Calibration (`ECE₁₀`, lower is better):** **3.34 mean** (EN **2.24**, RU **4.43**).
- **Relevant Subtasks:** `BFCL native` **92.74**, `CLINC150 + OOS` **92.39**, `BANKING77` **90.82**, `When2Call` **85.62**, `SNLI` **87.78**, `ANLI` **86.40**, `TERRa (RU NLI)` **85.99**, `ContractNLI` **75.74**, `EvalSafe-ONet` **82.45**, `SafePyramid` **1.60** (weak on complex adversarial safety taxonomies at 0.8B).
- **Published GGUF Quantization Impact (`0.8B`):** `Q4_K_M` drops only `-0.148` EN / `-0.835` RU; `Q8_0` drops `-0.015` EN / `-0.036` RU.
- **Architectural note:** Because the 6 full-attention layers are bidirectional (`is_causal: false`), `llama.cpp` requires `--no-cache-prompt --no-context-shift`, and PyTorch forward passes read logits at the final prompt token over `new256-profile.json` token IDs (`A..JU`) in one prefill step with zero autoregressive decoding.

### 3.2 `t-tech/T-lite-*` and `t-tech/T-pro-*` (Generative LLMs)

| Model Identifier | Release | Params | Architecture | Languages | Context | License | Weights (BF16 / Q4_K_M) | Suitability for SafeShip |
|---|---|---|---|---|---|---|---|---|
| `t-tech/T-lite-it-2.1` | 2025-12-22 | 8.19B | `Qwen3-8B` (SFT + GRPO + SLERP, non-thinking) | RU, EN | 32k (131k YaRN) | Apache-2.0 | 16.38 GB / 5.03 GB | **Unsuitable** for local gateway (>16× param target, >10× weight target). Strong RU/EN tool-calling benchmarks (`enBFCL 62.2`, `ruBFCL 56.5`). |
| `t-tech/T-lite-it-1.0` | 2024-12-10 | 7.61B | `Qwen2.5-7B` | RU, EN | 32k | Apache-2.0 | 15.23 GB / 8.10 GB (Q8) | **Unsuitable** (superseded, 7.6B, no tool calling). |
| `t-tech/T-pro-it-2.1` / `2.0` / `1.0` | 2024–2025 | 32.76B | `Qwen3-32B` / `Qwen2.5-32B` | RU, EN | 32k–40k | Apache-2.0 | 65.5 GB / 19.76 GB | **Unsuitable** (server-class 32B). |
| `t-tech/T-pro-it-2.0-eagle` | 2025-07-18 | 508.6M | 1-layer EAGLE speculative draft head | EN, RU | 40k | Apache-2.0 | 1.02 GB | **Not standalone** (coupled to 32B `T-pro-it-2.0`). |

### 3.3 `t-tech/T-Search` (Agentic Corpus Retriever)

| Model Identifier | Release | Params | Architecture | Languages | License | Weights | Suitability |
|---|---|---|---|---|---|---|---|
| `t-tech/T-Search` | 2026-07-13 | 35.95B total (~3B active MoE) | `Qwen3.6-35B-A3B` | EN, RU | Apache-2.0 | ~70 GB BF16 / 21.7 GB Q4 | **Unsuitable** (36B MoE corpus retriever). |

### 3.4 Legacy `t-bank-ai/*` Compact BERT / RoBERTa Classifiers (2022)

| Model Identifier | Release | Params | Base / Architecture | Languages | License | Weights (FP32) | Published Benchmarks | Suitability |
|---|---|---|---|---|---|---|---|---|
| `t-bank-ai/response-quality-classifier-tiny` | 2022-05-31 | ~29.4M | `BertForSequenceClassification` on `cointegrated/rubert-tiny2` (3L) | **RU only** | MIT | 116.8 MB | Relevance F0.5 0.82, Specificity F0.5 0.81 | **Unsuitable**: Russian-only chit-chat dialogue quality; lacks EN and PL; requires full fine-tuning on weak multilingual base. |
| `t-bank-ai/response-quality-classifier-base` | 2022-05-31 | ~178M | `BertForSequenceClassification` on `DeepPavlov/rubert-base-cased-sentence` | **RU only** | MIT | 711.5 MB | Relevance F0.5 0.84, Specificity F0.5 0.83 | **Unsuitable**: Russian-only, >500 MB FP32, chit-chat only. |
| `t-bank-ai/response-quality-classifier-large` | 2022-05-31 | ~355M | `RobertaForSequenceClassification` on `ruRoberta-large` | **RU only** | MIT | 1.42 GB | Relevance F0.5 0.86, Specificity F0.5 0.85 | **Unsuitable**: Russian-only, 1.42 GB. |
| `t-bank-ai/response-toxicity-classifier-base` | 2022-05-31 | ~163M | `BertForSequenceClassification` on `Skoltech/russian-inappropriate-messages` | MIT card (**Caveat:** Skoltech base is `cc-by-nc-sa`) | 653.9 MB | OK F1 0.94, Toxic F1 0.295 | **Unsuitable**: Russian toxicity only + NC base license risk. |
| `t-bank-ai/ruDialoGPT-small` / `-medium` | 2022-07-12 | 125M / 355M | GPT-2 Russian chit-chat | **RU only** | MIT | 551 MB / 1.52 GB | SSA 0.57 / 0.735 | **Unsuitable**: Russian chit-chat generator. |

### 3.5 Non-NLP Releases Audited for Completeness
- `t-tech/T-one` (71.7M Conformer CTC streaming Russian telephony ASR, Apache-2.0) — speech recognition, not text classification.
- `t-tech/flex-sae` (CUDA Triton kernels for sparse autoencoders) — kernels, not a model.
- `t-tech/qantara-checkpoints` (~21M JEPA robotics world model) — robotics, not NLP.

---

## 4. Strategic Conclusion on T-Bank Models

- **`t-tech/T-Decision-1-0.8B` is genuinely relevant and locally tested in SafeShip's benchmark suite (Experiment E & Cascade Experiment G).** Its single-pass bidirectional classification design aligns directly with SafeShip's semantic classification stage without requiring fine-tuning.
- **Why it is NOT automatically chosen as the sole default production model:** Its weight footprint (2.72 GB BF16 / 978 MB Q4_K_M) and resident RAM exceed SafeShip's `<=500 MB` / `<=1 GB RAM` target envelope, and it lacks official ONNX Runtime support for zero-dependency CPU deployment.
- **Final decision** is deferred to empirical measurement on `test.jsonl` (n=228) and `challenge.jsonl` (n=61) in `research/MODEL_BENCHMARKS.md` and `research/MODEL_SELECTION.md`.
