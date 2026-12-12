# SafeShip — Claude Code Integration & Compatibility Matrix

**Verified against:** Local Claude Code CLI `~/.local/bin/claude` (`2.1.302`) and official Claude Code documentation (`https://code.claude.com/docs/en/*`, audited 2026-12-12).

## 1. Two Supported Integration Modes

SafeShip supports two official, non-invasive integration modes with stock Claude Code CLI (no fork, no global `~/.claude/` mutations):

### Mode 1 (Primary Security Boundary): Constrained MCP Intermediation
```bash
CLAUDE_CODE_DISABLE_FILE_MENTIONS=1 claude \
  --tools "" \
  --strict-mcp-config \
  --mcp-config .safeship/mcp-config.json \
  --settings .safeship/claude-settings.json \
  --permission-mode dontAsk \
  --allowedTools "mcp__safeship__*"
```
- **Why this is the strongest boundary:** `--tools ""` removes all built-in tools (`Bash`, `Read`, `Edit`, `Write`, `WebFetch`, `Agent`, `CronCreate`, etc.) from Claude Code. `--strict-mcp-config` restricts tool execution exclusively to the SafeShip MCP server (`integrations/mcp/server.py`).
- Every tool call passes deterministically through SafeShip Gateway **before execution**, and every tool output is filtered/redacted **inside SafeShip before a single byte returns to Claude Code or OTel telemetry**.
- `CLAUDE_CODE_DISABLE_FILE_MENTIONS=1` (supported in `v2.1.302`, added in `v2.1.299`) prevents `@file` prompt attachments from bypassing tool mediation.
- Dynamic capability updates are pushed via MCP `notifications/tools/list_changed` (SafeShip advertises `capabilities.tools.listChanged: true`).

### Mode 2 (Developer-Ergonomic Hybrid Mode): Hooks + MCP + Restricted Built-ins
When a developer wants stock Claude Code built-in tools inside an isolated VM/workspace alongside SafeShip's structured protected-resource MCP tools:
- `--settings .safeship/claude-settings.json` attaches `UserPromptSubmit`, `PreToolUse` (with `"onFailure": "block"`, supported in `v2.1.302` since `v2.1.295`), and `PostToolUse` hooks routed to `integrations/claude_code/hook_bridge.py`.
- `PreToolUse` evaluates built-in tool calls (`Read`, `Edit`, `Write`, `Bash`) against the SafeShip Gateway HTTP/UDS API and blocks unauthorized actions (`permissionDecision: "deny"` or exit `2`).
- `UserPromptSubmit` registers the submitted prompt into the Gateway's trusted intent store (with explicit caveat below regarding non-human triggers).
- `PostToolUse` applies best-effort `updatedToolOutput` scrubbing on built-in tool outputs as defense-in-depth.

## 2. Verified Compatibility Matrix (`v2.1.302`)

| Mechanism | Observable Events | Blockable Events | Modifiable Events | Available Information | Mandatory? | Mediates All Required Ops? | Appropriate as Security Boundary? |
|---|---|---|---|---|---|---|---|
| **Hooks** (`PreToolUse`, `UserPromptSubmit`, `PostToolUse`, `PermissionRequest`, `SessionStart`) | Session lifecycle, prompts, pre/post tool calls, failures, config/file changes. Blind to `@file` (unless disabled), `!` shell escapes, skill shell commands (`<v2.1.332`). | `PreToolUse` (`deny`/exit 2), `UserPromptSubmit` (`block`/exit 2), `PermissionRequest` (JSON only — exit 2 ignored!). Cannot undo side effects in `PostToolUse`. | `PreToolUse`: `updatedInput`. `PostToolUse`: `updatedToolOutput` (fails open on `PostToolUseFailure`, timeout, schema mismatch, OTel pre-hook capture). `UserPromptSubmit`: cannot rewrite prompt. | `session_id`, `prompt_id`, `cwd`, `tool_name`, `tool_input` (canonicalized paths), `tool_use_id` (not on `PermissionRequest`), `mcp_server.{name,source}`, `prompt` (no human-vs-internal origin field). | No unless enterprise managed (`allowManagedHooksOnly: true` + `onFailure: "block"`). Bypassed by `--bare` / `--safe-mode`. | No (fails open without `onFailure: "block"`; opaque shell commands; `PostToolUseFailure` unredacted). | **No (standalone).** Strong defense-in-depth gate when `onFailure: "block"` is set. |
| **MCP Intermediation** (`--tools ""` + `--strict-mcp-config` + SafeShip MCP Server) | 100% of mediated tool calls, typed inputs, raw execution outputs, and errors. | 100% of mediated tool operations before execution. Can enforce mandatory human UI confirmation via `_meta["anthropic/requiresUserInteraction"]`. | Complete pre-execution input canonicalization and true pre-return output redaction/aggregation/opaque-handle substitution (including error messages!). | Typed tool name, validated arguments, session/project context, server-held secrets, full pre-redaction outputs. Does not see raw user prompts alone (paired with CLI wrapper / `UserPromptSubmit`). | Yes when launched via SafeShip wrapper (`--tools ""`, `--strict-mcp-config`) or enterprise `managed-mcp.json` + managed `permissions.deny`. | **Yes** for all tool side effects & disclosure control when built-in tools are removed. | **Yes — Primary Execution & Disclosure Boundary.** |
| **Managed Settings & Permission Rules** | None natively (pair with OTel). | Whole tools (`permissions.deny`), file globs (`Read`/`Edit`), MCP server allow/deny, `disableBypassPermissionsMode`, `allowedProviders`. | None (static allow/ask/deny only). | Static tool names, gitignore path globs, domain patterns, scalar params. | Yes for non-admin workstation users (OS-protected `/Library/Application Support/ClaudeCode/managed-settings.json`, fail-closed JSON). | No (Anthropic explicitly warns Bash pattern rules are bypassable and not a security boundary). | **Yes for static capability lockdown**; No for dynamic semantic/content policy. |
| **Native Bash Sandbox** (Seatbelt / bwrap) | Sandbox violation stderr / OTel counts. | Shell writes outside cwd, denied read paths, direct sockets outside `allowedDomains`. | Credential masking via `sandbox.credentials`. | OS paths, proxy hostnames only. | No by default; partial via managed `sandbox.*`. | No — skips `Read`/`Edit`/`Write`/`WebFetch`, command hooks, local MCP servers, `excludedCommands`, `!` commands. | **No** (explicitly documented by Anthropic: *"Bash sandboxing isn't a security boundary"*). |
| **Whole-Process Isolation** (VM / Container / `Claude-Cage`) | External VM/host telemetry, network proxy logs. | All filesystem access, processes, IPC, network egress for Claude Code + all tools/hooks. | Mounted workspace views, egress proxy filtering. | Kernel/filesystem/network flows; no turn-level semantic intent. | Yes when Claude runs inside the VM. | Yes for OS/host containment; No for semantic authorization. | **Yes — Primary Host & Execution Isolation Boundary.** |
| **Model Gateway** (`ANTHROPIC_BASE_URL`) | Full LLM API requests/responses, `tool_use` / `tool_result`, session/agent/prompt headers. | Whole API requests, model allowlists, spend caps. | Strongly discouraged by Anthropic (breaks `anthropic-beta`, prompt caching, preserved-thinking). | Full conversation transcript & API headers; blind to local side effects until next turn. | Yes when pinned via managed `allowedProviders: ["customEndpoint"]`. | No (cannot intercept local tool execution). | **Yes for API governance & audit**; No for local tool mediation. |
| **Programmatic / CLI Wrapper** (`safeship claude` + `claude -p` / interactive wrapper) | Direct capture of authentic human task text, session lifecycle, stream-json events. | Enforces `--tools`, `--strict-mcp-config`, `--settings`, `CLAUDE_CODE_DISABLE_FILE_MENTIONS=1`, and registers verified task state before invoking Claude. | Injects session ID, MCP config, and per-session settings without touching global `~/.claude/`. | Authentic raw human prompt before Claude ever sees it. | Yes for sessions started via `safeship claude`. | Yes when combined with MCP intermediation + VM isolation. | **Yes — Trusted User Intent Entrypoint.** |

## 3. Visible vs Callable vs Actually Authorized Tools

Per Section 22, SafeShip explicitly separates three layers:
1. **Visible tools:** Tools advertised to Claude Code in `tools/list` (dynamically updated via `notifications/tools/list_changed` when capabilities change, e.g., on task switch or approval grant).
2. **Callable tools:** Tools Claude Code is technically able to invoke (`mcp__safeship__*` in Mode 1; plus restricted built-ins in Mode 2).
3. **Actually authorized operations:** Evaluated deterministically on EVERY single invocation inside `PermissionEngine.evaluate()` against organization restrictions, explicit user denials, scoped grants, local ML semantic relevance, and active task/session bindings. Even if a tool remains visible in Claude's context, unauthorized calls are blocked at execution time and never touch protected host resources.

## 4. Known Version-Specific Notes (`v2.1.302`)

- **Verified present in `v2.1.302`:** `--tools`, `--strict-mcp-config`, `--mcp-config`, `--settings`, `--restricted`, `--permission-mode`, `--output-format json|stream-json`, `--include-hook-events`, `onFailure: "block"` on command/HTTP hooks, `PostToolUse.updatedToolOutput`, `CLAUDE_CODE_DISABLE_FILE_MENTIONS=1`, MCP `tools/list_changed`.
- **Important security caveats on `v2.1.302`:**
  - `UserPromptSubmit` also fires for `/loop`, background subagent reports, cross-session messages, and (on `<v2.1.328`) Code Mode outputs without an origin flag. SafeShip's `safeship claude` wrapper therefore registers trusted user intent directly from the human CLI/dashboard (`SourceTrust.VERIFIED_USER_MESSAGE`), and Mode 1 disables `CronCreate`, `SendMessage`, and `Agent` via `--tools ""`.
  - Never combine `--bare` with hooks (`--bare` disables hooks from `--settings`).
  - `PermissionRequest` hooks ignore exit code `2`; SafeShip mediates via `PreToolUse` (which respects both JSON `permissionDecision: "deny"` and exit code `2`) plus `onFailure: "block"`.
  - Default Seatbelt credential hiding requires `v2.1.341+`; therefore SafeShip does not rely on native Seatbelt alone and enforces host isolation via VM/workspace boundaries + MCP intermediation.

## 5. Primary Documentation Sources

- `https://code.claude.com/docs/en/hooks.md`
- `https://code.claude.com/docs/en/mcp.md`
- `https://code.claude.com/docs/en/managed-mcp.md`
- `https://code.claude.com/docs/en/managed-settings.md`
- `https://code.claude.com/docs/en/permissions.md`
- `https://code.claude.com/docs/en/sandboxing.md`
- `https://code.claude.com/docs/en/sandbox-environments.md`
- `https://code.claude.com/docs/en/llm-gateway-protocol.md`
- `https://code.claude.com/docs/en/cli-reference.md`
- `https://code.claude.com/docs/en/headless.md`
