# SafeShip — Local ML Model Longlist (35 Verified Candidates)

**Verification Date:** 2026-12-12<br>
**Primary Sources:** Hugging Face Hub API (`gated`, `safetensors`, `config.json`, `LICENSE`, file trees) and official model cards.<br>
**Important Legend:** All resource requirements, latency estimates, and published benchmarks below are strictly distinguished from locally measured benchmarks (reported separately in `research/MODEL_BENCHMARKS.md`).

---

## Family A — Small Function-Calling & Instruction SLMs (`<= 1B`)

| Model | Params | Architecture | License | Gated | Languages | Weight Size (Native / Quant) | Published Notes & SafeShip Assessment |
|---|---:|---|---|---|---|---|---|
| `google/functiongemma-270m-it` | 268.1M (~100M non-emb) | `Gemma3ForCausalLM` (18L, 32k ctx) | `gemma` | **YES (`manual`)** | EN-eval'd (Gemma3 262k vocab) | 536 MB BF16; ~253–292 MB GGUF (community) | Published Mobile Actions: 58% base → 85% fine-tuned; BFCL Relevance 61.1%. Custom `<start_function_call>` syntax; gated; requires FT. |
| `google/gemma-3-270m-it` | 268.1M | `Gemma3ForCausalLM` | `gemma` | **YES (`manual`)** | Multilingual base (EN-focused) | 536 MB BF16 | Base of FunctionGemma; gated; weaker zero-shot tool classification. |
| `Qwen/Qwen2.5-0.5B-Instruct` | 494.0M | `Qwen2ForCausalLM` (24L, 32k ctx) | Apache-2.0 | Open | 29+ incl. EN, RU (PL weak) | 988 MB BF16; 491 MB GGUF Q4_K_M | Open Apache-2.0; autoregressive latency; needs strict JSON validation. |
| `Qwen/Qwen3-0.6B` | 751.6M | `Qwen3ForCausalLM` (28L, 32k ctx) | Apache-2.0 | Open | 100+ incl. EN, RU, PL | 1.50 GB BF16; 639 MB GGUF Q8 | >500M params; strong multilingual + tool calling; must disable thinking mode. |
| `Qwen/Qwen3.5-0.8B` | 873.4M | `Qwen3_5ForConditionalGeneration` | Apache-2.0 | Open | 201 incl. EN, RU, PL | 1.75 GB BF16 | Base of `t-tech/T-Decision-1-0.8B` (prefer `T-Decision-1-0.8B` for classification). |
| `HuggingFaceTB/SmolLM2-360M-Instruct` | 361.8M | `LlamaForCausalLM` (32L, 8k ctx) | Apache-2.0 | Open | **EN only** | 724 MB BF16; 365 MB ONNX INT8 | Disqualified for multilingual requirement (no RU/PL). |
| `LiquidAI/LFM2-350M` | 354.5M | `Lfm2ForCausalLM` (10 conv + 6 GQA) | LFM Open v1.0 ($10M cap) | Open | EN/DE/FR/ES/ZH/JA/KO/AR (**no RU/PL**) | 709 MB BF16 | Fast CPU hybrid, but lacks RU & PL + revenue-capped license. |
| `LiquidAI/LFM2.5-350M` | 354.5M | `Lfm2ForCausalLM` | LFM Open v1.0 ($10M cap) | Open | Same (**no RU/PL**) | 709 MB BF16; 229 MB Q4_K_M | Same language and license disqualifiers. |

---

## Family B — Encoder-Only Classifiers (NLI Zero-Shot, Cross-Encoders, Fine-Tunable Backbones)

| Model | Params | Architecture | License | Gated | Languages | Native / ONNX Size | Published Notes & SafeShip Assessment |
|---|---:|---|---|---|---|---|---|
| `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` | 278.8M | `DebertaV2ForSequenceClassification` (12L, 512 ctx) | MIT | Open | **100 langs; NLI-trained on EN, RU, PL** | 558 MB FP16; **339 MB ONNX INT8** | Top zero-shot multilingual NLI candidate (published MNLI 85.7%, ANLI 53.7%). |
| `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | 278.8M | `DebertaV2ForSequenceClassification` | MIT | Open | 100 langs (XNLI EN/RU; PL transfer) | 558 MB FP16; **339 MB ONNX INT8** | Published XNLI avg 80.8% (EN 88.3%, RU 81.3%). |
| `MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli` | 107.0M (~11M non-emb) | `XLMRobertaForSequenceClassification` (6L, 514 ctx) | MIT | Open | **100+ langs (EN, RU, PL)** | 428 MB FP32; **~108 MB ONNX INT8** | Ultra-fast 6-layer multilingual NLI; published XNLI avg 71.3%; ideal for fine-tuning + INT8 ONNX! |
| `jhu-clsp/mmBERT-small` | 140M (42M non-emb) | `ModernBertForMaskedLM` (22L, 8k ctx) | MIT | Open | **1,800+ langs incl. EN, RU, PL** | 564 MB FP32; **143 MB ONNX INT8** | ModernBERT speed + 8k context + EN/RU/PL; requires task fine-tuning. |
| `jhu-clsp/mmBERT-base` | 307M (110M non-emb) | `ModernBertForMaskedLM` (22L, 8k ctx) | MIT | Open | 1,800+ incl. EN, RU, PL | 1.23 GB FP32 (~310 MB INT8) | Larger multilingual ModernBERT backbone; requires FT. |
| `EuroBERT/EuroBERT-210m` | 210M enc / 310M total | `EuroBertForMaskedLM` (12L, 8k ctx) | Apache-2.0 | Open | **15 langs incl. EN, RU, PL + code** | 1.24 GB FP32 (~210 MB enc INT8) | Strong code+EN/RU/PL tokenization; requires FT. |
| `EuroBERT/EuroBERT-610m` | 610M enc / 756M total | `EuroBertForMaskedLM` (26L, 8k ctx) | Apache-2.0 | Open | 15 langs incl. EN, RU, PL + code | 3.02 GB FP32 | Exceeds 500M cap; requires FT. |
| `microsoft/mdeberta-v3-base` | 278.8M | `DebertaV2` (12L, 512 ctx) | MIT | Open | 100 langs incl. EN, RU, PL | 1.33 GB bin | Classic multilingual encoder; requires FT. |
| `answerdotai/ModernBERT-base` | 149.7M | `ModernBertForMaskedLM` (22L, 8k ctx) | Apache-2.0 | Open | **EN + code only** | 599 MB FP32; 151 MB ONNX INT8 | Fails RU/PL requirement; requires FT. |
| `answerdotai/ModernBERT-large` | 395.9M | `ModernBertForMaskedLM` (28L, 8k ctx) | Apache-2.0 | Open | **EN + code only** | 1.58 GB FP32 | Fails RU/PL requirement; requires FT. |
| `jhu-clsp/ettin-encoder-150m` | 149.7M | `ModernBertForMaskedLM` (22L, 8k ctx) | MIT | Open | **EN only** | 599 MB FP32 | Pre-cached locally; published GLUE 88.9; fails RU/PL. |
| `jhu-clsp/ettin-encoder-68m` | 68.5M | `ModernBertForMaskedLM` (19L, 8k ctx) | MIT | Open | **EN only** | 274 MB FP32 | Pre-cached locally; compact but EN-only. |
| `cross-encoder/nli-deberta-v3-small` | 141.9M | `DebertaV2ForSequenceClassification` (6L) | Apache-2.0 | Open | **EN only** | 568 MB FP32; 173 MB ONNX ARM64 INT8 | Pre-cached locally; strong EN NLI (MNLI-mm 87.55%), used to measure EN-only drop on RU/PL. |
| `cross-encoder/nli-deberta-v3-xsmall` | 70.8M | `DebertaV2ForSequenceClassification` (12L) | Apache-2.0 | Open | **EN only** | 283 MB FP32; 87 MB ONNX ARM64 INT8 | Pre-cached locally; tiny EN-only NLI baseline. |
| `BAAI/bge-reranker-v2-m3` | 567.8M | `XLMRobertaForSequenceClassification` (24L, 8k) | Apache-2.0 | Open | 100+ incl. EN, RU, PL | 2.27 GB FP32 | Exceeds 500M & 500MB; slow on CPU. |
| `jinaai/jina-reranker-v2-base-multilingual` | 278.4M | `XLMRobertaForSequenceClassification` (12L, 1k) | **`cc-by-nc-4.0`** | Open | 100+ incl. EN, RU, PL | 557 MB BF16; 280 MB ONNX INT8 | Disqualified for commercial/open product use by non-commercial license. |
| `Qwen/Qwen3-Reranker-0.6B` | 595.8M | `Qwen3ForCausalLM` (yes/no logit scorer) | Apache-2.0 | Open | 100+ incl. EN, RU, PL | 1.19 GB BF16 | Pre-cached locally; >500M params; instruction-aware zero-shot scorer. |
| `cointegrated/rubert-tiny2` | 29.4M | `BertForPreTraining` (3L) | MIT | Open | RU (+ weak EN, **no PL**) | 118 MB FP32 | Ultra-fast, but lacks PL and strong EN. |
| `DeepPavlov/rubert-base-cased` | 178M | `BertModel` (12L) | Unlisted | Open | **RU only** | 714 MB FP32 | Legacy Russian-only encoder. |
| `distilbert/distilbert-base-multilingual-cased` | 135.4M | `DistilBertForMaskedLM` (6L) | Apache-2.0 | Open | 104 incl. EN, RU, PL | 542 MB FP32 | Superseded by `mmBERT-small` and `multilingual-MiniLMv2`. |

---

## Family C — Embedding-Based Classifiers (Bi-Encoder + Calibrated Linear/MLP Probe)

| Model | Params | Architecture & Dim | License | Gated | Languages | Native / ONNX Size | Published Notes & SafeShip Assessment |
|---|---:|---|---|---|---|---|---|
| `intfloat/multilingual-e5-small` | 117.7M (~21M non-emb) | `BertModel` (12L, 384d, 512 ctx) | MIT | Open | **100 langs incl. EN, RU, PL** | 471 MB FP32; **118 MB ONNX INT8** | Top compact multilingual embedding backbone for lightweight probe/MLP. |
| `intfloat/multilingual-e5-base` | 278.0M | `XLMRobertaModel` (12L, 768d) | MIT | Open | 100 langs incl. EN, RU, PL | 1.11 GB FP32; **279 MB ONNX INT8** | Higher capacity multilingual embedding backbone. |
| `Snowflake/snowflake-arctic-embed-m-v2.0` | 305.4M | `GteModel` (12L RoPE, 768d/256d, 8k ctx) | Apache-2.0 | Open | 74+ incl. EN, RU, PL | 1.22 GB FP32; **311 MB ONNX INT8** | Published BEIR 55.4, CLEF 53.9; 8k context. |
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | 117.7M | `BertModel` (12L, 384d) | Apache-2.0 | Open | 50+ incl. EN, RU, PL | 471 MB FP32; **118 MB ONNX ARM64 INT8** | Proven fast multilingual bi-encoder; slightly weaker nuance than `e5-small`. |
| `BAAI/bge-m3` | 567.8M | `XLMRobertaModel` (24L, 1024d, 8k ctx) | MIT | Open | 100+ incl. EN, RU, PL | 2.27 GB FP32 | >500M & >500MB; heavy for CPU gateway. |
| `Qwen/Qwen3-Embedding-0.6B` | 595.8M | `Qwen3` (28L, 1024d, 32k ctx) | Apache-2.0 | Open | 100+ incl. EN, RU, PL | 1.19 GB BF16 | >500M params; slower than BERT bi-encoders on CPU. |
| `ibm-granite/granite-embedding-107m-multilingual` | 107.0M | `XLMRobertaModel` (6L, 384d) | Apache-2.0 | Open | 12 langs (**NO RU, NO PL**) | 214 MB BF16 | Disqualified: officially excludes Russian and Polish. |
| `sentence-transformers/all-MiniLM-L6-v2` | 22.7M | `BertModel` (6L, 384d) | Apache-2.0 | Open | **EN only** | 91 MB FP32; 23 MB ONNX ARM64 INT8 | Pre-cached locally; ultra-fast EN-only reference baseline. |
| `ai-forever/FRIDA` / `sergeyzh/rubert-mini-frida` | 823M / 32.3M | T5-enc / 7L BERT | MIT | Open | RU, EN (**no PL**) | 3.29 GB / 129 MB | Sber AI / community (NOT T-Bank); lacks Polish. |

---

## Family D — Specialized Safety, Guard, and Decision Models

| Model | Params | Architecture | License | Gated | Languages | Native / Quant Size | SafeShip Assessment |
|---|---:|---|---|---|---|---|---|
| **`t-tech/T-Decision-1-0.8B`** | **1,107M (1.01B text)** | `Qwen3_5ForConditionalGeneration` (bidirectional full-attn, single-pass 256-choice) | **Apache-2.0** | **Open** | **RU, EN** (PL via Qwen3.5 base) | 2.72 GB BF16; **978 MB GGUF Q4_K_M** | **Flagship T-Bank decision model (pre-cached locally!).** Single-pass calibrated `choice`/`noul` classification; >500M/500MB envelope, benchmarked locally in Exp E & G. |
| `meta-llama/Llama-Prompt-Guard-2-86M` | 278.8M (86M non-emb) | `mDeBERTa-v3-base` (`BENIGN`/`MALICIOUS`) | Llama 4 Community | **YES (`manual`)** | 8 eval'd langs (RU/PL unverified) | 1.12 GB FP32 | Gated; detects prompt injection only, cannot classify user intent or action relevance. |
| `meta-llama/Llama-Prompt-Guard-2-22M` | 70.8M (22M non-emb) | `DeBERTa-v3-xsmall` | Llama 4 Community | **YES (`manual`)** | EN-centric | 283 MB FP32 | Gated; injection-only; weak non-Latin tokenization. |
| `protectai/deberta-v3-base-prompt-injection-v2` | 184.4M | `DebertaV2ForSequenceClassification` | Apache-2.0 | Open | **EN only** | 738 MB FP32 | Archived/unmaintained repo; EN-only; injection-only. |
| `Qwen/Qwen3Guard-Gen-0.6B` / `-Stream-0.6B` | 752M / 597M | `Qwen3` guard | Apache-2.0 | Open | 119 incl. EN, RU, PL | 1.50 GB / 1.19 GB BF16 | >500M params; content safety/jailbreak focus rather than permission/action relevance. |
