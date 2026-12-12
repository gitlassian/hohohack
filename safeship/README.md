# SafeShip — Local Semantic Security Gateway for AI Coding Agents

> **Claude-Cage / Lima `vz`** provides hardware execution isolation.<br>
> **A lightweight local ONNX INT8 classifier** provides offline semantic understanding of user intent, action relevance, and permission language.<br>
> **A deterministic Gateway** enforces permissions, scopes, approvals, opaque credential handles, and Layer 1–6 output redaction.<br>
> **The human** retains authority over protected resources.

SafeShip is a standalone local security gateway (independent of the parent hackathon demo) engineered for real coding agents such as **Claude Code** (`v2.1.302`) and isolated Linux VMs (**`Lee-xeo/Claude-Cage`** and **Lima `vz`** on Apple Silicon).

---

## Verified Highlights (Locally Measured on Apple M4, 16 GiB RAM)

| Dimension | Verified Measurement |
|---|---|
| **Selected Local Production Classifier** | `intfloat/multilingual-e5-small` + Quantization-Aware Calibrated Probe (**Zero-Torch ONNX Runtime INT8 CPU**, `safeship-e5-small-probe-onnx-int8`) |
| **Model Footprint & Runtime** | **117.7M params**, **113.06 MB** on disk, **713.59 MB** RAM Δ, **0** PyTorch/Transformers/Sklearn runtime imports, **100% offline CPU** (no GPU required, zero text generation) |
| **Warm CPU Latency (Classifier)** | **P50 = 37.55 ms**, **P95 = 44.96 ms** (target: ≤ 50 ms P50, ≤ 150 ms P95) |
| **Classifier-Only Quality (Frozen Test, n=228)** | Relevance Macro F1 **0.942**, Permission Macro F1 **0.836**, Explicit Denial Recall **95.0%**, Intent Mismatch Recall **92.1%**, ECE **0.017**, Structured Validity **100.0%** |
| **System Quality (Classifier + Deterministic Policy)** | Frozen Test (n=228): **99.1%** exact match, **0.0% FAR** (0/108, 95% CI [0.0%, 3.4%]), **0.0% FDR** · Hard Challenge (n=61): **93.4%** exact match, **0.0% FAR** (0/42, 95% CI [0.0%, 8.4%]) |
| **Multilingual Support (EN / RU / PL)** | EN `99.1%` PolExact (`0.0%` FAR) · RU+RU-EN `98.5%` (`0.0%` FAR) · PL+PL-EN `100.0%` (`0.0%` FAR) |
| **Hardware VM Isolation Verification** | Real Apple `Virtualization.framework` (`vz`) Linux 6.18.22 arm64 VM booted via `limactl`; authorized `pytest` ran inside VM (`4 passed`), host secrets & policies verified `ISOLATED` |
| **MCP & Claude Code Verification** | Official `mcp==2.3.0` stdio server (`13` tools, `tools.list_changed=true`) & `PreToolUse`/`PostToolUse` hook subprocess verified `PASS`; stock `claude 2.1.302` CLI launch verified (`BLOCKED` only on local `/login` auth) |
| **ShopFast 12 Demo Scenarios & Test Suite** | **12/12** demos `PASS`, **25/25** unit/integration/reliability/usability/E2E `pytest` tests `PASS`, **0** raw synthetic secrets in tool outputs or SQLite audit logs |

---

## Architecture Overview

```text
HUMAN USER (Trusted CLI / Web Dashboard — X-SafeShip-Human-Token)
     │  Verified user intent (VERIFIED_USER_MESSAGE)
     │  Verified approvals (VERIFIED_HUMAN_APPROVAL)
     ▼
SAFESHIP GATEWAY DAEMON (127.0.0.1:8765 + SQLite WAL + Policies)
     ├── Deterministic Permission Engine (Org > Denial > Grant > Policy > Fail-Closed)
     ├── Local ML Classifier (113 MB Zero-Torch ONNX INT8 CPU — advisory only)
     ├── Layer 1–6 Bidirectional Redactor & Opaque Credential Handles (cred_hnd_*)
     └── Scrubbed Structured Audit Log (JSONL)
     │
     ├──► PROTECTED HOST RESOURCES (NEVER mounted in VM)
     │
     └──► CLAUDE CODE (--tools "" --strict-mcp-config)  ◄──►  CLAUDE-CAGE / LIMA vz VM
          (Mediated via SafeShip MCP Server / PreToolUse)      (Sanitized /workspace only)
```

See `docs/ARCHITECTURE.md` and `docs/INTEGRATION_DECISION.md` for logical/physical topologies and trust boundaries.

---

## Quickstart

```bash
cd safeship
make setup
make model  # first run only, downloads the public E5 encoder and builds ONNX locally

# Run full unit, integration, reliability, usability, and 12-demo E2E tests
make test

# Run all 12 reproducible ShopFast scenarios
make demo

# Start SafeShip Gateway + Local Developer Dashboard (http://127.0.0.1:8765/)
make start

# In another terminal — inspect status, launch Claude Code, manage approvals & audit
.venv/bin/safeship status
.venv/bin/safeship claude --project shopfast --project-root examples/shopfast \
  --task "Find out why payment requests are failing."
.venv/bin/safeship approvals
.venv/bin/safeship permissions
.venv/bin/safeship audit --jsonl
```

---

## Key Documentation & Research Reports

- **Environment & Architecture:** `docs/ENVIRONMENT.md`, `docs/ARCHITECTURE.md`, `docs/INTEGRATION_DECISION.md`, `docs/THREAT_MODEL.md`, `docs/LIMITATIONS.md`
- **External Integrations:** `docs/CLAUDE_CAGE_RESEARCH.md`, `docs/CLAUDE_CODE_INTEGRATION.md`, `docs/INSTALLATION.md`, `docs/DEMO.md`, `docs/TESTING.md`, `docs/PERFORMANCE.md`
- **Policies & Permissions:** `docs/PERMISSIONS.md`, `docs/POLICY_REFERENCE.md`, `policies/default.yaml`, `policies/development.yaml`, `policies/strict.yaml`, `policies/schema.json`
- **ML Research & Benchmarks:** `research/TBANK_MODEL_RESEARCH.md`, `research/MODEL_LONGLIST.md`, `research/MODEL_SHORTLIST.md`, `research/DATASET_METHODOLOGY.md`, `research/MODEL_BENCHMARKS.md`, `research/MODEL_SELECTION.md`, `research/ABLATION_STUDY.md`, `research/model_results.json`
- **Verified Machine Evidence:** `benchmarks/results/vm_verification.json`, `benchmarks/results/claude_code_verification.json`, `benchmarks/results/gateway_performance.json`, `benchmarks/results/ablation_results.json`
