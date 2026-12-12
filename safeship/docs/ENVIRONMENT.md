# SafeShip — Environment Discovery Report

**Captured at:** 2026-12-12<br>
**Workspace root:** `<repo>`<br>
**SafeShip standalone directory:** `<repo>/safeship`

## 1. Host Hardware & Operating System

| Property | Observed Value |
|---|---|
| Operating System | macOS 26.4.1 (Build `25E253`, Darwin Kernel `25.4.0`) |
| CPU | Apple M4 (10-core, `arm64`) |
| GPU / Neural Compute | Apple M4 integrated GPU (10 cores, Metal 4) |
| Unified RAM | 16 GiB (`17,179,869,184` bytes) |
| Disk Space Available | 92 GiB free on `/System/Volumes/Data` (460 GiB total) |

## 2. Installed Runtimes & Toolchains

| Tool | Status | Path / Version |
|---|---|---|
| Python 3.14 | Installed | `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3` (`3.14.3`) |
| Python 3.13 | Installed | `/opt/anaconda3/bin/python` (`3.13.9`) |
| Python 3.12 | Installed (uv) | `cpython-3.12.13` — used for isolated `safeship/.venv` |
| Python 3.11 | Installed (uv) | `cpython-3.11.15` |
| `uv` | Installed | `~/.local/bin/uv` (`0.11.25`) |
| Node.js / npm | Installed | `/opt/homebrew/bin/node` (`v26.0.0`) |
| Rust (`cargo`/`rustc`) | Not installed | — |
| Go (`go`) | Not installed | — |
| Git | Installed | `git version 2.50.1 (Apple Git-155)` |

## 3. Virtualization & Container Runtimes

| Runtime | Status | Details |
|---|---|---|
| Lima (`limactl`) | **Installed** | `/opt/homebrew/bin/limactl` (`2.1.4`), 0 active instances initially |
| Docker CLI | Installed (daemon stopped) | `Docker version 29.6.2`; daemon socket not running (`~/.docker/run/docker.sock`) |
| OrbStack / Tart / vfkit / QEMU | Not installed | — |

## 4. AI Coding Agent & Local ML Runtimes

| Component | Status | Details |
|---|---|---|
| Claude Code CLI | **Installed** | `~/.local/bin/claude` (`2.1.302`) |
| Ollama | Not installed | — |
| `llama.cpp` (`llama-cli`) | Not installed | — |
| `mlx_lm` | Not installed globally | Available for isolated installation in `safeship/.venv` |
| Hugging Face Local Cache | Present | Pre-cached models include `t-tech/T-Decision-1-0.8B`, `cross-encoder/nli-deberta-v3-small`, `cross-encoder/nli-deberta-v3-xsmall`, `jhu-clsp/ettin-encoder-150m`, `jhu-clsp/ettin-encoder-68m`, `cross-encoder/ettin-reranker-68m-v1`, `Qwen/Qwen3-Reranker-0.6B`, `sentence-transformers/all-MiniLM-L6-v2` |

## 5. Repository Isolation & Safety Hygiene

- The parent repository `<repo>` contains the existing HoHoHack hackathon project (`e2e-ai-chat/`, `README.md`, `STATUS.md`, `docker-compose.yml`).
- **Rule enforced:** SafeShip is developed completely independently under `safeship/` with its own isolated Python virtual environment (`safeship/.venv`), policy files, SQLite database, datasets, synthetic demo project (`examples/shopfast/`), tests, and documentation.
- Existing parent repository files are untouched.
- Global `~/.claude/` configuration and user secrets are never read or modified; Claude Code integration uses per-invocation flags (`--settings`, `--mcp-config`, `--strict-mcp-config`) and project-local configuration.
- No secrets, tokens, or real user credentials were inspected or logged during discovery.

## 6. Stack Selection Rationale (Grounded in Host Environment)

Given the verified environment (Apple M4 16 GiB RAM, Python 3.12 via `uv`, Node.js v26, Lima 2.1.4, Claude Code 2.1.302, no Rust/Go toolchains installed):
- **Core Gateway, Policy Engine, MCP Server, CLI, Dashboard API, Local ML Service:** Python 3.12 inside `safeship/.venv` using FastAPI + Uvicorn (Unix domain socket + authenticated localhost HTTP), SQLite (WAL mode), Pydantic v2, PyYAML + JSON Schema, official `mcp` Python SDK, `click` + `rich` for CLI, and vanilla modern HTML/CSS/JS served directly by the Gateway for the lightweight zero-build developer dashboard.
- **ML Inference Runtimes:** PyTorch (CPU / MPS), Transformers, Sentence-Transformers, ONNX Runtime (FP32 + INT8 dynamic quantization), Scikit-learn, and MLX (Apple Silicon native benchmark option).
- **VM Isolation Adapter:** Built against real Claude-Cage / Lima (`limactl`) virtualization on macOS Apple Silicon (details finalized after Phase One research in `docs/CLAUDE_CAGE_RESEARCH.md` and `docs/INTEGRATION_DECISION.md`).
