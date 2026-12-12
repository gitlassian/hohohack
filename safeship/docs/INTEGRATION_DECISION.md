# SafeShip — Integration Architecture Decision Record

**Date:** 2026-12-12<br>
**Inputs:** `docs/ENVIRONMENT.md`, `docs/CLAUDE_CAGE_RESEARCH.md`, `docs/CLAUDE_CODE_INTEGRATION.md`.

---

## 1. Candidate Topologies Evaluated (Section 5.5)

- **Option A — Claude Code inside VM (`Claude-Cage` / Lima `vz`) + Host-side SafeShip Gateway & Local ML Classifier + Host MCP Bridge**
- **Option B — Claude Code on Host + SafeShip Gateway-managed VM execution tools (`--tools ""` + `--strict-mcp-config`)**
- **Option C — `Claude-Cage` as VM runtime + Custom Agent Harness replacing Claude Code**
- **Option D — Alternative lightweight isolation runtime (`Lima vz` / `agent-vm` / container / Seatbelt)**

---

## 2. Comparative Evaluation Matrix

| Criterion | Option A (Claude inside VM + Host SafeShip Gateway via Host MCP) | Option B (Stock Claude on Host + `--tools ""` + Gateway-managed VM tools) | Option C (VM + Custom Harness) | Option D (Direct Lima `vz` / `agent-vm` Runtime) |
|---|---|---|---|---|
| **Security Coverage** | **High** (kernel/VM isolation for Claude Code + host-only protected resources + MCP mediation; caveat: if built-ins stay enabled inside VM, `Claude-Cage` lacks domain allowlist when egress is open). | **High for mediated tools** (100% tool execution & output redaction mediated by SafeShip MCP; execution runs inside isolated VM; caveat: Claude Code Node process runs on host). | High (full control over prompt/tool loop), **rejected** per product mandate ("do not replace Claude Code just because a custom harness is easier to control"). | **Very High** (`limactl` / `vz` runs locally on Apple Silicon without Mihomo external proxy requirement; supports workspace-only read/write mounts excluding protected resources!). |
| **Integration Complexity** | Medium-High (requires `Claude-Cage` profile unlock + external non-CN proxy node + `CheckWording`-compliant `kind: "host"` plugin + guest `--tools ""` flags). | **Low-Medium** (stock local `claude` CLI v2.1.302 + `--tools ""` + `--strict-mcp-config` + SafeShip MCP server + VM Execution Broker). | High (rebuilding Claude Code UX, tool loop, compaction, streaming). | **Low** (`limactl 2.1.4` already installed on host; same `vz` hypervisor as `Claude-Cage`). |
| **Time to Working Prototype** | Medium (blocked locally if no remote non-CN proxy is configured for Mihomo). | **Fast** (works immediately with locally installed `claude 2.1.302` + real `Lima vz` VM!). | Slow. | **Fast** (`limactl` works locally offline/online immediately). |
| **Cross-Platform Compatibility** | macOS arm64/amd64, Windows x64, Linux KVM. | macOS, Linux, Windows (wherever Claude Code + VM/container runs). | High. | macOS (`vz`/QEMU), Linux (KVM/QEMU). |
| **Maintenance Burden** | Low (no fork of `Claude-Cage` needed; uses `cage agent` Protocol v1 + `kind: "host"` plugin). | **Low** (uses official stable Claude Code CLI flags + MCP v2 + `PreToolUse` hooks). | Very High (drift from official Claude Code). | Low (standard `limactl` YAML & CLI). |
| **Performance Overhead** | Low (reverse-SSH MCP bridge ~2–5ms + local ML classifier <30ms; VM RAM ~1–2 GB). | **Very Low** (local stdio MCP <2ms + local ML classifier <30ms; VM only executes workspace commands). | Medium. | Low (Apple `vz` boots in seconds; native arm64 near-bare-metal CPU). |
| **Agent Compatibility** | **100% stock Claude Code** inside Debian 13 VM. | **100% stock Claude Code** on host (`v2.1.302` verified). | **0% stock Claude Code** (violates priority). | **100% stock Claude Code** (runs either inside Lima VM or on host targeting Lima VM). |
| **Deterministic Enforcement** | **Strong** when paired with `--tools ""` + `--strict-mcp-config` + host-side protected resources + Host Mode `commands` OFF. | **Strongest practical mediation** on developer laptop: `--tools ""` removes unmediated host built-ins; all protected resources & redaction stay inside host SafeShip Gateway; tests/code execute inside VM! | Strong, but sacrifices real Claude Code. | **Strong**: clean workspace mounted into `vz` VM while `protected-resources/`, `policies/`, and `.safeship/` NEVER enter the VM! |
| **Developer Experience** | Seamless inside `Claude-Cage` workbench / `cage claude`, once proxy is configured. | **Zero-friction**: `safeship claude` launches stock Claude Code in 1 command with zero external proxy setup. | Poor (unfamiliar CLI). | Seamless (`safeship vm start` / automatic detection). |

---

## 3. Selected Physical Architecture: Unified Option A + Option B Dual-Topology with Real `Claude-Cage` & `Lima vz` Backends

Because `Lee-xeo/Claude-Cage` **physically embeds Lima v2 (`vz` on Apple Silicon)** and exposes two clean fork-free integration points (`cage agent` Protocol v1 + `kind: "host"` MCP plugins), **we do not have to choose between an unusable mock and a hard-blocked external proxy!**

SafeShip implements a **single clean physical separation** that supports **both** real deployment modes seamlessly:

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                               HOST MACHINE                                  │
│                                                                             │
│  ┌──────────────────────┐       Trusted Channel (CLI / Local Web UI)        │
│  │      HUMAN USER      │─────────────────────────────────────────┐         │
│  └──────────────────────┘                                         │         │
│                                                                   v         │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │                       SAFESHIP GATEWAY DAEMON                         │  │
│  │  • Trusted Intent Store (SourceTrust = VERIFIED_USER_MESSAGE)         │  │
│  │  • Deterministic Permission Engine (Org > Denial > Grant > Policy)    │  │
│  │  • Local ML Classifier (ONNX Runtime INT8 + optional T-Decision-1)    │  │
│  │  • Approval Manager (VERIFIED_HUMAN_APPROVAL, SHA-256 bound)          │  │
│  │  • Layer 1–6 Output Redactor & Opaque Credential Handle Executor      │  │
│  │  • SQLite WAL State Store + Scrubbed Audit Log + Developer Dashboard  │  │
│  └──────────────┬───────────────────────────────────────┬────────────────┘  │
│                 │                                       │                   │
│                 │ Reads ONLY after                      │ MCP stdio /       │
│                 │ deterministic ALLOW                   │ Reverse-SSH MCP   │
│                 v                                       v                   │
│  ┌──────────────────────────────┐     ┌──────────────────────────────────┐  │
│  │   PROTECTED HOST RESOURCES   │     │      CLAUDE CODE (Stock CLI)     │  │
│  │  (NEVER mounted inside VM!)  │     │  • --tools "" (Mode 1 strict)    │  │
│  │  • protected-resources/      │     │  • --strict-mcp-config           │  │
│  │  • demo-config/production    │     │  • PreToolUse onFailure=block    │  │
│  │  • synthetic-data/           │     │  • CLAUDE_CODE_DISABLE_FILE_     │  │
│  │  • policies/ & .safeship/    │     │    MENTIONS=1                    │  │
│  └──────────────────────────────┘     └─────────────────┬────────────────┘  │
│                                                         │                   │
│                                     Execution Broker    │ (Runs inside VM   │
│                                     (Authorized ops)    │  in Option A, or  │
│                                                         │  on Host in B)    │
│                                                         v                   │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │        ISOLATED EXECUTION VM (Claude-Cage Debian 13 / Lima vz)        │  │
│  │  • Apple Virtualization.framework (vz) arm64 hardware VM              │  │
│  │  • Mounts ONLY sanitized project workspace (services/, tests/, docs/) │  │
│  │  • Host ~/.ssh, ~/.aws, protected-resources/, policies/ UNREACHABLE   │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Why This Solves Every Constraint Honestly
1. **Real `Claude-Cage` (`Lee-xeo/Claude-Cage`) support without a fork:**
   - `integrations/claude_cage/adapter.py` drives `cage agent` Protocol v1 (`status`, `environment.start/stop`, `project.open/remove`, `network.pause`, `cage claude`).
   - `integrations/claude_cage/plugin/` packages SafeShip's MCP server as a **`kind: "host"` plugin** verified to contain **zero** `hostbridge.CheckWording()` forbidden tokens (`"cage"`, `"guest"`, `"virtual machine"`, `"vm"`).
   - Explicitly requires Host Mode `commands` plugin OFF and keeps protected host resources outside the mounted project folder.
2. **Real Apple Silicon VM execution verified TODAY on this machine via `LimaVMAdapter` (`limactl 2.1.4` / `vz`):**
   - Because `Lee-xeo/Claude-Cage` is not pre-installed on this host and requires a remote non-CN proxy server for its Mihomo `EgressGate`, SafeShip also provides `integrations/claude_cage/lima_adapter.py` using the **exact same `Lima` + `Apple Virtualization.framework (vz)` hypervisor engine** already installed locally (`limactl 2.1.4`).
   - This lets us boot a real hardware-isolated Linux VM, mount ONLY sanitized workspace code (proving `protected-resources/` does NOT exist inside the VM!), execute authorized project tests inside the real VM, and verify denied operations never touch the VM!
3. **Real stock `Claude Code` CLI (`v2.1.302`) support:**
   - `safeship claude` launches real `~/.local/bin/claude` with `--tools "" --strict-mcp-config --mcp-config <generated> --settings <generated>` (or Hybrid Mode with `PreToolUse` `onFailure: "block"` + `UserPromptSubmit` + `PostToolUse` hooks), without ever modifying `~/.claude/`.
4. **Strict Separation of Components (Section 2):**
   - Claude Code CLI process ≠ Anthropic Model API ≠ SafeShip Gateway daemon ≠ Local ML Classifier ≠ VM Execution Environment ≠ Host Protected Resources. Every boundary is explicit in code, audit records, and threat model.
