# SafeShip — Installation & Quickstart Guide

## 1. Prerequisites

- **OS:** macOS (Apple Silicon verified on M4, macOS 26.4) or Linux
- **Python:** `3.12` (managed automatically via `uv` into isolated `safeship/.venv`)
- **Optional VM Backend:** `limactl` (`brew install lima`) or [`Lee-xeo/Claude-Cage`](https://github.com/Lee-xeo/Claude-Cage)
- **Optional Agent CLI:** Stock [Claude Code CLI](https://code.claude.com) (`claude`, verified with `v2.1.302`)

## 2. Reproducible Local Installation

```bash
cd safeship

# Create isolated Python 3.12 virtual environment
uv venv --python 3.12 .venv

# Install project and test dependencies & SafeShip CLI
uv pip install --python .venv/bin/python -e '.[test]'

# The repository contains trained probes and manifests. Rebuild the large
# encoder files and tokenizer locally before running the demo or web adapter.
make model
```

## 3. Starting SafeShip Gateway & Dashboard

```bash
# Start Gateway daemon + local ONNX INT8 classifier + local web dashboard
.venv/bin/safeship start --policy default --classifier auto
```
- Gateway API: `http://127.0.0.1:8765`
- Developer Dashboard: `http://127.0.0.1:8765/`
- Runtime auth tokens (`0600`): `.safeship/runtime.json`

## 4. Checking Live Status

```bash
.venv/bin/safeship status
```

## 5. Launching Stock Claude Code Under SafeShip Protection

```bash
# Strict MCP-only boundary (recommended: removes all unmediated built-ins via --tools "")
.venv/bin/safeship claude \
  --project shopfast \
  --project-root examples/shopfast \
  --task "Find out why payment requests are failing."

# Or Hybrid mode (PreToolUse fail-closed hooks + SafeShip MCP tools)
.venv/bin/safeship claude \
  --hybrid \
  --project shopfast \
  --project-root examples/shopfast \
  --task "Find and fix a bug in the payment calculation."
```
*(Global `~/.claude/` settings are never modified; isolated configs are written under `.safeship/claude-sessions/<session_id>/`.)*

## 6. Managing Approvals, Permissions, and Audit Logs

```bash
# View pending human-in-the-loop approval cards
.venv/bin/safeship approvals

# Approve strictly scoped aggregated access (one-time)
.venv/bin/safeship approvals --approve <APPROVAL_ID> --option ALLOW_AGGREGATED_ONCE

# Inspect and revoke active scoped grants
.venv/bin/safeship permissions
.venv/bin/safeship permissions --revoke <GRANT_ID>

# Inspect or export scrubbed audit events
.venv/bin/safeship audit
.venv/bin/safeship audit --jsonl > audit.jsonl
```

## 7. Integrating with `Lee-xeo/Claude-Cage` or Direct Lima `vz` VM

### Option A: `Lee-xeo/Claude-Cage` (`kind: "host"` MCP Plugin)
1. Keep Host Mode `commands` plugin **OFF** in Claude-Cage.
2. Copy `integrations/claude_cage/plugin/` into `~/.claude-cage/plugins/safeship-gateway/`.
3. Mount ONLY the sanitized project workspace (never `protected-resources/` or `safeship/policies/`) in Claude-Cage.
4. Start SafeShip Gateway on the host (`safeship start`); guest Claude Code accesses SafeShip tools over Claude-Cage's authenticated reverse-SSH MCP bridge (`127.0.0.1:18962`).

### Option B: Direct Lima `vz` VM (Zero External Proxy Required on Apple Silicon)
```bash
.venv/bin/safeship vm start --instance safeship-vm --source-project examples/shopfast
.venv/bin/safeship vm status --instance safeship-vm
.venv/bin/safeship vm stop --instance safeship-vm
```
