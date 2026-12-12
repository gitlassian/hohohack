# Claude-Cage Technical Research Report

**Primary Target Investigated:** `https://github.com/Lee-xeo/Claude-Cage`<br>
**Inspected Commit (`main`):** `3031b31bc410fdef974c0a7015a67b7d25223a7d` (2026-12-12)<br>
**Latest Release Tag:** `v0.2.5` (commit `181d28f9d50aeb692653c4a4c67e42e30eb6b280`, 2026-12-03/04)<br>
**License:** MIT (`LICENSE:1-22`; upstream base [`sylvinus/agent-vm`](https://github.com/sylvinus/agent-vm), MIT; bundled Mihomo v1.19.33 is GPL-3.0; bundled QEMU on Intel/Windows is GPL-2.0; vendored Lima v2 / sshocker / gvisor-tap-vsock are Apache-2.0).

---

## 1. Project Identity & Disambiguation

Several open-source projects share the name `claude-cage`:

| Repository | Tech Stack | Status | Suitability for SafeShip |
|---|---|---|---|
| **`Lee-xeo/Claude-Cage`** *(Primary)* | Go + embedded Lima v2 (`vz`/QEMU) Debian 13 VM + Mihomo proxy + fail-closed `EgressGate` + Workbench + host MCP bridge | 11.5k ★, active (`v0.2.5`, npm `claude-cage@0.2.5`) | **Canonical target**; Tier-1 Apple Silicon `vz` VM + official `cage agent` CLI + `kind: "host"` MCP plugin bridge. |
| `sylvinus/agent-vm` *(Upstream base)* | Go + embedded Lima v2 (`vz`/QEMU) + rooted reverse-SSHFS + working `netguard` domain allowlist + per-project & `--scratch` VMs | 195 ★, MIT | Notable architectural reference: retains domain allowlists, `allow localhost:<port>`, read-only `.git`, and ephemeral VMs that `Claude-Cage` stripped. |
| `PACHAKUTlQ/ClaudeCage` | Linux Bubblewrap namespaces (shell) | 159 ★, archived, AGPL-3.0 | Linux-only, archived. |
| `zbateson/claude-cage` | Bubblewrap / Docker + git filtering | 5 ★, BSD-2-Clause | Lightweight container alternative; no VM boundary on macOS. |
| `svenjacobs/claude-cage`, `miitchpls/claude-cage` | Podman / Docker | 2–14 ★ | Container wrappers only. |
| `anthropics/sandbox-runtime` (`srt`) | Official Seatbelt / Bubblewrap OS process sandbox | 7.5k ★, Apache-2.0 | Official lightweight process sandbox; weaker than VM isolation. |

---

## 2. Virtualization Analysis (Section 5.1)

1. **Virtualization technology:** Embedded **Lima v2** (`third_party/lima`, `internal/limaembed/limaembed.go:40-173`).
   - **macOS Apple Silicon (`darwin/arm64`):** Apple **`Virtualization.framework` (`vz`)** via vendored `Code-Hex/vz/v3` (`internal/vm/driver_vz_darwin.go`), host-to-guest SSH over `vsock`.
   - **macOS Intel (`darwin/amd64`):** Bundled QEMU + HVF (`internal/vm/driver_qemu.go`).
   - **Windows x64 (`windows/amd64`):** Bundled QEMU + WHPX (WSL2 and HCS are explicitly rejected in `internal/vm/networkconfined.go:18-24` because they bypass `gvisor-tap-vsock`).
   - **Linux (`amd64`/`arm64`):** QEMU + KVM (or rootless Docker/Podman with `systemd` + cgroup v2 in Cloud/VPS mode, `internal/containerenv/engine.go:232-241`).
2. **Guest OS:** Fixed to **Debian 13 (Trixie)** (`template:debian-13`, `internal/vm/lima.go:413-469`), pinned SHA-512 `genericcloud` qcow2 images (`third_party/lima/templates/_images/debian-13.yaml:4-11`), 24 GiB sparse disk, provisioning Node.js 24, Python 3, Git, `gh`, `code-server`, Chromium (`cage-browser` user), and unmodified `@anthropic-ai/claude-code`.
3. **VM start/stop lifecycle:**
   - `vm.Lima.Start()` (`internal/vm/lima.go:825-898`) validates `vm.Confined()` (`reverse-sshfs` + `builtin` SFTP) and `vm.NetworkConfined()` (`vz`/`qemu` only), sets `noImplicitPortForwards: true`, attaches `gvisor-tap-vsock` to `cage.EgressGate`, boots the guest, mounts projects, starts the host MCP bridge, and runs 11 safety checks before opening egress.
   - `vm.Lima.Stop()` (`internal/vm/lima.go:900-922`) performs graceful shutdown (`instance.StopGracefully`) with QMP/forcible cleanup fallback (`internal/vm/stop_unix.go:17-56`).
4. **Headless execution:** Supported via `cage serve`, `cage start`, `cage stop`, `cage claude [args]`, `cage run`, and `cage agent ...` (`cmd/cage/main.go:40-96,503-508`). Caveat: requires profile password unlock (supported headlessly via `cage agent call account.unlock --input -`), and browser OAuth requires VNC only if not using API-key auth on the `default` account.
5. **Programmatic lifecycle management:** First-class via two official interfaces:
   - **`cage agent` JSON CLI (`protocol: 1`)** (`internal/agentcli/cli.go`, `internal/workbench/agent.go:58-174`): `capabilities`, `doctor`, `call <op>` (`status`, `environment.start/stop`, `project.open/remove/refresh`, `network.check/pause`, `terminals.create`), `socket /api/<path>` (NDJSON WebSocket bridge), and async `job <id> --wait`.
   - **Private localhost HTTP + WS API** (`internal/workbench/server.go:347-666`) discovered via `0600` `~/.claude-cage/control.json` (`{port, token, pid, controller}`).
6. **Snapshots & state reset:**
   - Live hypervisor snapshots (`savevm` / `VZVirtualMachine.saveMachineState`) are **NOT supported**.
   - **State reset** is supported via `cage start --reset` (destroys VM disk and re-clones from stopped `base` template, `internal/vm/lima.go:471-494`) and **Device Reset** (`POST /api/environment/device-reset/execute`, `internal/workbench/device_reset.go:160-224`, wiping traces and rotating SMBIOS/MAC/machine-id/`vz-identifier`).
7. **Separate state per session:** **No within a single profile** (hard-pinned to 1 persistent Debian 13 VM per profile, `cmd/cage/main.go:659-675`; `--scratch` rejected in `internal/cli/start_options_test.go:74`). Coarse-grained separation is possible via separate `CLAUDE_CAGE_CONFIG=/path/to/profile/config.json` directories.
8. **Supported host OSes:** macOS 14+ Apple Silicon (Tier-1 `vz`), macOS 14+ Intel (`QEMU+HVF`), Windows 10/11 x64 (`QEMU+WHPX`, no Win ARM64), Linux x86_64/ARM64 (`QEMU+KVM` or rootless container server mode).

---

## 3. Agent Integration Analysis (Section 5.2)

1. **Where Claude Code runs:** **Inside the Debian 13 guest VM** (`~/.local/bin/claude`, `internal/cage/guest-tools.sh:238-245`), invoked via workbench PTY, host CLI bridge `cage claude [args...]` (`internal/workbench/host_cli.go:138-452`), or structured stream-json runner (`internal/cliconversation/provider.go:74-120`).
2. **Stock Claude Code CLI:** Yes — unmodified `@anthropic-ai/claude-code`, wrapped thinly by `/usr/local/libexec/claude-wrapper/claude` solely for `CLAUDE_CONFIG_DIR` multi-account selection (`internal/cage/claude-account.py`).
3. **User settings:** Host `~/.claude/` is **never** automatically imported. `cage claude [args]` forwards native CLI flags (`--settings`, `--mcp-config`, `--strict-mcp-config`, `--tools`, `-p`) straight into the guest.
4. **MCP servers & Host Bridge (`computer`):**
   - Host controller runs a stateless Streamable HTTP MCP server (`internal/hostbridge/bridge.go:75-117`) on host `127.0.0.1:<ephemeral>` protected by a 64-hex Bearer token (`~/.claude-cage/host-tools.token`).
   - Reverse SSH forwards it into guest `127.0.0.1:18962` and `/run/host-tools/mcp.sock` (`internal/workbench/host_tools.go:28-33,262-272`).
   - Aggregates enabled **`kind: "host"`** plugins (running on the host OS with access to host `127.0.0.1` services!) and `kind: "guest"` plugins into the `computer` MCP server registered in guest `~/.claude.json`.
   - **Critical quirk (`internal/hostbridge/bridge.go:180-250`):** `hostbridge.CheckWording()` **rejects any plugin** whose tool/prompt names, descriptions, or JSON schemas contain `"cage"`, `"guest"`, `"virtual machine"`, `"vm"`, `"虚拟机"`, or `"客机"`. SafeShip's Claude-Cage plugin MUST strictly avoid these strings!
5. **External host service connectivity:** Direct VM-to-host TCP (`127.0.0.1`, RFC1918, host IPs) is blocked by `EgressGate`. The **official, fork-free** way to connect guest Claude Code to a host-side SafeShip Gateway is a **`kind: "host"` MCP plugin** running on the host!
6. **Observing agent lifecycle events:** Built-in SSE event stream (`GET /api/notifications/events`, watching `~/.local/share/workbench/cli-channels/*/state.json` via `cli_events_watch.py`), live session state scanner (`agent_activity.py`), `stream-json` runner, and stock Claude Code hooks inside the VM.

---

## 4. Resource Isolation Analysis (Section 5.3)

1. **Host filesystem access:** Confined **reverse-SSHFS** backed by Go's **`os.OpenRoot(localPath)`** (`third_party/sshocker/pkg/reversesshfs/rooted.go:20-60`), preventing symlink escapes outside mounted project roots.
2. **Directories visible to VM:** Only `~/.claude-cage-downloads`, explicitly opened project folders, and temporary `--add-dir` paths. `$HOME`, `~/.ssh`, `~/.claude`, `~/.claude-cage`, and bare `.git` roots are explicitly refused (`internal/mounts/safety.go:45-132`).
3. **Keeping restricted data outside VM:**
   - **Works at the directory boundary:** Any protected directory kept outside the mounted project folder is unreachable by the VM!
   - **Critical gap inside mounted folders:** Cage has **no per-file filtering** inside a shared project folder, disables `reversesshfs.Guard` (`internal/limaembed/limaembed.go:136-139`), and mounts `.git` writable (`internal/workbench/projects.go:183-185`). Therefore, **SafeShip MUST keep protected resources outside the VM-mounted workspace** (or mount a clean workspace copy) and serve restricted resources exclusively through SafeShip's host-side Gateway!
   - **Critical gap with Host Mode:** Enabling Cage's built-in `commands` plugin (`AllowAnyDir: true`) breaks containment; SafeShip requires Host Mode `commands` to remain **OFF**.
4. **Environment variables:** Host `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, and all proxy env vars are explicitly stripped before entering the VM (`cmd/cage/main.go:631-633`, `internal/vm/lima.go:424`).
5. **Per-project isolation:** All concurrently opened projects in one Cage profile share **the same Debian 13 VM** and Linux user. True cross-project VM isolation requires separate `CLAUDE_CAGE_CONFIG` profiles or per-project Lima VM instances.

---

## 5. Network & Data-Flow Analysis (Section 5.4)

1. **VM Network:** User-mode `gvisor-tap-vsock` NIC wrapped by host-side **`EgressGate`** (`internal/cage/gate.go`, `internal/cage/egress.go`). Allows **public IPv4 TCP only** via bundled **Mihomo v1.19.33** (`MATCH,REJECT`, zero direct fallback) and DoH over proxy; blocks UDP, IPv6, `127.0.0.0/8`, RFC1918, host IPs, and mainland China exits; closes all active TCP connections if any of 11 safety checks fail or 90s lease expires.
2. **Custom Authorized Model Gateway / Local Proxy Limitations (Source-Verified!):**
   - `ANTHROPIC_BASE_URL` works on the `default` account inside the VM **only for external public non-CN HTTPS endpoints** (additional managed accounts strip `ANTHROPIC_BASE_URL` in `internal/cage/claude-account.py:104-107`).
   - **Same-host / localhost proxies (`127.0.0.1`) are explicitly blocked** by `internal/managedproxy/local_node.go:30-65` and `internal/cage/managed_proxy.go:5-8`.
   - **No in-app domain allowlist:** Cage explicitly clears upstream `agent-vm`'s `netguard` domain allowlist (`internal/limaembed/limaembed.go:101-123`). Once `EgressGate` is open, any guest process with shell/network access can reach arbitrary public IPv4 destinations unless an **external upstream proxy** enforces a domain allowlist (e.g., `api.anthropic.com` only) or built-in shell/network tools are removed from Claude Code via `--tools ""`.
3. **Implication for local developer testing without external remote proxy:** Because `Lee-xeo/Claude-Cage` refuses to open its Mihomo `EgressGate` without a remote non-CN upstream proxy server, SafeShip implements:
   - Full native `Claude-Cage` integration (`cage agent` adapter + `CheckWording`-compliant `kind: "host"` MCP plugin) for users running `Claude-Cage` with an upstream proxy, **AND**
   - A native **`LimaVMAdapter`** driving the locally installed **`limactl 2.1.4`** (`Apple Virtualization.framework` / `vz` + Linux VM — the exact hypervisor technology embedded inside `Claude-Cage`) so SafeShip can boot and verify real hardware-virtualized VM isolation locally with zero external proxy dependency!
