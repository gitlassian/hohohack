# SafeShip — Honest Limitations & Known Gaps

SafeShip follows **Section 3.8 (Evidence over Claims)** and does not claim absolute security or zero leakage. Below are all verified technical limitations in the current implementation:

## 1. Real External Integration Status on This Workstation
1. **Live Claude Code LLM Turn (`claude -p`) — `BLOCKED` on local login:**<br>
   - Local stock Claude Code CLI (`2.1.302`) is installed and our MCP stdio server (`integrations/mcp/server.py`) + hook subprocess (`integrations/claude_code/hook_bridge.py`) + session config generation (`--tools "" --strict-mcp-config --mcp-config ... --settings ...`) are verified `PASS`.
   - However, running a live Claude API turn returned `"Not logged in · Please run /login"` because no interactive Anthropic OAuth session or `ANTHROPIC_API_KEY` is active in this environment. Once the user logs in (`claude /login` or exports `ANTHROPIC_API_KEY`), `safeship claude --task "..."` works immediately without code changes.
2. **Stock `Lee-xeo/Claude-Cage` Binary (`cage`) — Not Pre-Installed Locally:**<br>
   - `ClaudeCageAdapter` (`cage agent` Protocol v1) and our `CheckWording()`-compliant `kind: "host"` MCP plugin (`integrations/claude_cage/plugin/plugin.json`) are implemented and verified against `Lee-xeo/Claude-Cage` commit `3031b31b` (`v0.2.5`).
   - Because `cage` is not installed on this host and requires a remote non-CN proxy server for its Mihomo `EgressGate`, real Apple Silicon `Virtualization.framework` (`vz`) hardware VM isolation was instead booted and verified end-to-end via **`LimaVMAdapter` (`limactl 2.1.4`)**, which uses the exact same `Lima` + `vz` hypervisor stack embedded inside `Claude-Cage`.

## 2. Security Boundary Limitations
1. **Host-UID Co-location:** When the Gateway daemon and human CLI run under the same local macOS user account, a process escaping Claude Code on the host (if Mode 1 `--tools ""` is NOT used and no VM is running) could read `0600` `.safeship/runtime.json`. Full host-level separation requires running Claude Code inside the VM (Option A) or running the Gateway under a separate dedicated OS user.
2. **Mode 2 (Hybrid Built-in Tools) Gaps:** As verified in official Claude Code documentation (`docs/CLAUDE_CODE_INTEGRATION.md`), `PostToolUse.updatedToolOutput` fails open on `PostToolUseFailure`, timeouts, and pre-hook OpenTelemetry spans, and `Bash` command pattern matching is bypassable. **Mode 1 (`--tools ""` + `--strict-mcp-config`) is required for complete mediation of tool execution and output redaction.**
3. **`UserPromptSubmit` Non-Human Triggers on Claude Code `v2.1.302`:** Claude Code fires `UserPromptSubmit` for `/loop`, background subagent completions, and cross-session messages without a source discriminator. SafeShip therefore relies on human CLI/Dashboard task registration (`X-SafeShip-Human-Token`) as the authoritative intent source rather than unverified `UserPromptSubmit` alone.
4. **Stock `Claude-Cage` Egress Limitation:** `Lee-xeo/Claude-Cage` strips upstream `agent-vm`'s domain allowlist (`usernet.Names = nil`), allowing open guest processes to contact arbitrary public IPv4 hosts when `EgressGate` is open unless constrained by an external upstream proxy or `--tools ""`.
5. **Unstructured Secret Detection:** Layer 2–4 redaction catches standard credential prefixes, Bearer tokens, DB URLs, `key=val` patterns, PEM blocks, emails, phone numbers, SSNs, card numbers, and high-entropy 28+ char tokens, but cannot guarantee 100% detection of arbitrary short custom passwords embedded inside normal source code comments.

## 3. ML Classifier Limitations
1. **Synthetic Training Distribution:** The local classifier was trained and evaluated on our 1,085-sample synthetic EN/RU/PL benchmark (strictly disjoint across scenario families). Real enterprise codebases with domain-specific jargon outside the benchmark will require periodic validation and calibration.
2. **Probabilistic Semantics:** Even high-F1 local classifiers have nonzero error rates (quantified with Wilson 95% confidence intervals in `research/MODEL_BENCHMARKS.md`). SafeShip mitigates this by keeping ML strictly advisory beneath deterministic organization bans, explicit denial rules, fail-closed uncertainty handling, and mandatory output redaction.
3. **No External Model Network Inspection:** SafeShip measures and enforces disclosure strictly across mediated tool responses; it does not perform TLS MITM inspection of arbitrary host network traffic.
