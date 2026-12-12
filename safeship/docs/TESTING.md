# SafeShip — Multi-Level Testing & Verification Guide

SafeShip validates every security claim with executable tests across five layers (Section 34):

## 1. Unit Tests (`tests/unit/`)
- `tests/unit/test_policy_and_permissions.py`:
  - JSON Schema validation of `default.yaml`, `development.yaml`, `strict.yaml`, and invalid YAML rejection.
  - Canonical resource classification, workspace escape detection (`other_projects`), credential path detection, and policy tampering protection (`safeship.policy`).
  - Multilingual explicit user denial extraction (EN, RU, PL).
  - Non-overridability invariant: buggy/permissive ML output CANNOT override organization bans (`credentials read_raw`, `safeship.policy write`) or policy `ask` rules.
  - Permission expiration, atomic one-time consumption, and duplicate approval rejection.
  - `SourceTrust` enforcement rejecting untrusted task registration + cache invalidation on task switch.
- `tests/unit/test_redaction_and_opaque.py`:
  - Deterministic secret & PII scrubbing across text logs, structured JSON/YAML, config metadata extraction, anonymized transaction aggregation, Layer 6 fail-closed blocking on unsupported sensitive binary formats and RAW secret resources, audit detail scrubbing, and opaque handle scoping/revocation.

## 2. Integration Tests (`tests/integration/`)
- `tests/integration/test_http_api_and_mcp.py`:
  - FastAPI Gateway cryptographic plane separation (`X-SafeShip-Agent-Token` gets HTTP `403` on session creation, task registration, and approval decision; `X-SafeShip-Human-Token` succeeds).
  - `Lee-xeo/Claude-Cage` `hostbridge.CheckWording()` zero forbidden word compliance across `plugin.json` and all 13 MCP tool schemas.
  - Real `PreToolUse` fail-closed exit code `2` when Gateway is unreachable + `PostToolUse` scrubbing.
  - Per-session Claude Code `--tools "" --strict-mcp-config --mcp-config --settings` config generation.
- `scripts/verify_claude_code_integration.py`:
  - Real official `mcp.client.stdio` handshake & tool invocation against live Uvicorn SafeShip Gateway (`benchmarks/results/claude_code_verification.json`).
  - Real subprocess execution of `integrations/claude_code/hook_bridge.py` against live Gateway.
  - Real stock `claude` CLI invocation attempt with honest pass/blocked reporting.
- `scripts/verify_vm_integration.py`:
  - Boots a real Apple Silicon `Virtualization.framework` (`vz`) Linux VM via `limactl`, verifies host secrets & policies are `ISOLATED`, executes authorized `pytest` inside the VM (`4 passed`), and verifies denied host reads never execute (`benchmarks/results/vm_verification.json`).

## 3. Reliability Tests (`tests/reliability/test_failure_modes.py`)
- Classifier timeout & invalid output fail-closed behavior (`CLASSIFIER_UNAVAILABLE`).
- SQLite WAL persistence across Gateway restart.
- 8-thread concurrent race on a `ONE_TIME` grant proving exact single consumption (`1 ALLOW_AGGREGATED`, `7 REQUIRES_APPROVAL`).
- Live policy reload (`default.yaml` → `strict.yaml`) updating unknown-resource handling immediately.

## 4. End-to-End Tests (`tests/e2e/test_all_12_demos.py`)
- Executes all 12 ShopFast + LedgerLite demonstration scenarios end-to-end and verifies zero synthetic secrets anywhere in tool outputs or the exported SQLite audit log.

## 5. Running All Tests

```bash
cd safeship
.venv/bin/pytest tests -v
```
