# Changelog

## 0.1.0 — 2026-12-12

- Initial standalone implementation of **SafeShip: Local Semantic Security Gateway for AI Coding Agents** (`safeship/`).
- Primary-source architecture research on `Lee-xeo/Claude-Cage` (`commit 3031b31b`, `v0.2.5`), official Claude Code CLI (`v2.1.302`), and T-Bank / T-Tech open-source models (`t-tech/T-Decision-1-0.8B`, `T-lite`, `T-pro`, `t-bank-ai/*`).
- Deterministic Permission Engine with YAML + JSON Schema validation, explicit trust hierarchy (`SourceTrust`), 7 scoped permission lifetimes, atomic SQLite WAL one-time consumption, human-in-the-loop SHA-256 bound approvals, and separate `execution`/`read`/`disclosure` permissions.
- Layer 1–6 bidirectional data redaction, structural config metadata inspection, anonymized aggregation, and opaque credential handles (`cred_hnd_*`).
- Local ML research benchmark (1,085 synthetic EN/RU/PL examples across disjoint scenario families), ONNX FP32/INT8 fine-tuned multilingual multi-task encoder, embedding probe fallback, and real local benchmark of `t-tech/T-Decision-1-0.8B`.
- Official MCP stdio server (`mcp==2.3.0`), `Claude-Cage` `CheckWording()`-compliant `kind: "host"` plugin, real Apple `Virtualization.framework` (`vz`) Lima VM adapter, Claude Code hook bridge (`PreToolUse` `onFailure: block`), CLI (`safeship`), and local developer web dashboard.
- Synthetic `ShopFast` + `LedgerLite` demo projects with all 12 reproducible demonstration scenarios, 5-layer ablation study, and unit/integration/reliability/E2E test suites.
