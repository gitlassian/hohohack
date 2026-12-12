# SafeShip — System Architecture

## 1. Core Architectural Philosophy

> **Claude-Cage / Lima `vz`** provides hardware execution isolation.<br>
> **A local ML model** provides offline semantic understanding of intent, relevance, and permission language.<br>
> **A deterministic Gateway** enforces permissions, scopes, approvals, opaque handles, and output redaction.<br>
> **The human** retains ultimate authority over protected resources.

No single layer is treated as a silver bullet. In particular:
- Neither the external LLM (Claude) nor the local ML classifier is a security boundary.
- A VM alone does not prevent data disclosure if restricted files are mounted inside it or if the external model receives raw sensitive tool outputs.

---

## 2. Logical Topology

```text
                        HUMAN USER
                            |
              (Trusted CLI / Local Web UI)
                            v
                  TRUSTED INTENT & APPROVAL
                            |
                            v
                   SAFESHIP GATEWAY
                            |
           +----------------+----------------+
           |                                 |
           v                                 v
    LOCAL ML CLASSIFIER             DETERMINISTIC POLICY
    (Advisory Semantic               & PERMISSION ENGINE
     Intent / Relevance /            (Org > Denial > Grant >
     Permission Language)             Policy > Fail-Closed)
           |                                 |
           +----------------+----------------+
                            |
                +-----------+-----------+
                |                       |
                v                       v
      PROTECTED HOST RESOURCES     CLAUDE-CAGE / LIMA vz VM
      (Never mounted in VM)        (Sanitized workspace only)
      • Credentials (opaque)       • Project source & tests
      • Production configs         • Isolated execution
      • Restricted datasets        • Stock Claude Code CLI
```

---

## 3. Physical Process Topology

SafeShip strictly separates components that are often conflated:

| Process / Component | Physical Location | Trust Level | Accesses Raw Host Secrets? |
|---|---|---|---|
| **Human CLI / Local Dashboard** (`apps/cli`, `apps/dashboard`) | Host OS (`127.0.0.1`, `0600` `human_token`) | Trusted (`VERIFIED_USER_MESSAGE` / `VERIFIED_HUMAN_APPROVAL`) | No (displays redacted/metadata views only) |
| **SafeShip Gateway Daemon** (`gateway/transport/server.py`) | Host OS (`127.0.0.1:8765`, SQLite WAL `.safeship/safeship.db`) | **Trusted Computing Base (TCB)** | Reads protected resources locally ONLY when authorized, applies Layer 1–6 redaction before returning |
| **Local ML Inference Runtime** (`ml/runtime/loader.py`) | In-process ONNX Runtime INT8 (or local PyTorch/MPS) inside Host Gateway | Advisory (untrusted for authorization!) | Sees only `(user_request, structured action/resource metadata)` — NEVER sees raw credential/PII values |
| **SafeShip MCP Server** (`integrations/mcp/server.py`) | Host stdio subprocess (or `Claude-Cage` `kind: "host"` plugin over reverse-SSH) | Mediated Agent Boundary (`agent_token`) | No direct disk access; proxies strictly to Gateway `/api/v1/tools/invoke` |
| **Claude Code CLI** (`/usr/local/bin/claude`) | Guest VM (Option A / `Claude-Cage`) OR Host with `--tools "" --strict-mcp-config` (Option B) | **Untrusted Agent Process** | **NO** — never receives raw credentials or unredacted restricted datasets |
| **Anthropic Model API** (`api.anthropic.com`) | External Cloud | **External Untrusted Disclosure Sink** | **NO** — receives only post-redaction / post-aggregation / metadata-only / opaque-handle outputs |
| **Isolated Execution VM** (`Claude-Cage` Debian 13 `vz` / `Lima` Alpine `vz`) | Apple `Virtualization.framework` (`vz`) hardware VM | **Sandboxed Execution Environment** | **NO** — mounts ONLY sanitized `/workspace` (`services/`, `tests/`, `docs/`); `protected-resources/`, `policies/`, and `~/.ssh` are unreachable |

---

## 4. Trust Boundaries

```text
══════════════════════════════ TRUSTED HOST TCB ══════════════════════════════
  [Human CLI / Dashboard] ──(X-SafeShip-Human-Token)──► [SafeShip Gateway]
                                                          │  • Policy YAML (read-only to agent)
                                                          │  • SQLite WAL Store (sessions/grants/audit)
                                                          │  • Local ML Classifier (advisory only)
                                                          │  • Protected Host Resources (outside VM)
═══════════════════════ PRIVILEGE BOUNDARY (Agent Token) ═════════════════════
  [SafeShip MCP Server / PreToolUse Hook] ◄──(X-SafeShip-Agent-Token)──►
      • Can ONLY evaluate/invoke tools & request capabilities
      • HTTP 403 on task registration, approval decision, grant revocation, policy reload
═══════════════════════ EXECUTION ISOLATION BOUNDARY ═════════════════════════
  [Claude-Cage / Lima vz VM] (Sanitized /workspace ONLY; no host secrets)
═══════════════════════ EXTERNAL DISCLOSURE BOUNDARY ═════════════════════════
  [Anthropic Model API] (Receives only post-Layer-1–6 filtered tool responses)
```

---

## 5. Bidirectional Data Flows

### 5.1 Agent-to-Environment Request Pipeline (Section 25.1 & 29)
1. **Request validation** — structured tool schema validated by MCP / FastAPI Pydantic models.
2. **Session, task & resource resolution** — `ResourceRegistry` canonicalizes paths, detects workspace escapes (`other_projects`) and policy tampering (`safeship.policy`), and attaches trusted `sensitivity` + `categories`.
3. **Priority 1: Organization restrictions** — non-overridable `DENY` (raw credentials, policy writes, cross-project reads).
4. **Priority 2: Explicit user denials** — verified negative clauses from `TrustedTask.explicit_denials`.
5. **Priority 3: Hard policy DENY rules** — deterministic blocks (e.g., `hr.records`).
6. **Priority 4: Scoped grants** — atomic SQLite `BEGIN IMMEDIATE` lookup & one-time consumption (`ONE_TIME > TASK > SESSION > TIME_LIMITED > RESOURCE > PROJECT > PERMANENT`), strictly bound to `(session_id, project, task_id, resource, operation)`.
7. **Priority 5: Warm cache & fast-path deterministic rules (`bypass_ml: true`)** — low-risk source reads and test runs resolve in `<2ms` without invoking ML inference.
8. **Priority 6: Local ML semantic analysis** — runs offline ONNX INT8 classifier on `(trusted_user_request, action, resource_metadata)`; fails closed on unavailability, timeout, invalid output, or uncertainty; enforces `INTENT_MISMATCH`, `EXPLICIT_USER_DENIAL`, and `QUOTED_OR_REPORTED_PERMISSION` rejection; NEVER overrides policy `ask` or `deny`.
9. **Authorized execution** — runs strictly inside `ExecutionBroker` (VM backend for code/tests; local host broker for mediated protected resources).

### 5.2 Environment-to-Agent Disclosure Pipeline (Section 25.2 & 26)
1. **Layer 1:** Resource metadata & trusted sensitivity labels.
2. **Layer 2:** Deterministic secret/credential pattern scrubbing (Bearer tokens, API key prefixes, DB URL passwords, `key=val` secrets, PEM blocks).
3. **Layer 3:** Structured field filtering across JSON, YAML, `.env`, and nested tool dicts/lists.
4. **Layer 4:** Local PII & high-entropy token scrubbing (emails, phone numbers, SSNs/tax IDs, card numbers, synthetic/high-entropy strings).
5. **Layer 5:** Provenance tagging (`source_trust: "TOOL_OUTPUT_UNTRUSTED"`) on logs and external outputs.
6. **Layer 6:** Final output policy validation — blocks RAW disclosure of `SECRET`/`CREDENTIALS` resources even on misconfiguration, and fails closed (`UNSUPPORTED_OUTPUT_FORMAT`) on unsupported binary formats for sensitive resources.
7. **Audit recording** — `scrub_audit_details()` scrubs event details before SQLite insertion so raw secrets NEVER enter audit logs.

---

## 6. Human-in-the-Loop Approval Flow (Section 21)

```text
Claude Code                    SafeShip Gateway                     Human CLI / Web UI
    │                                 │                                     │
    │── invoke(read_restricted) ─────►│                                     │
    │                                 │── evaluate() -> REQUIRES_APPROVAL   │
    │                                 │── create_approval(SHA-256 params)   │
    │◄─ {decision: REQUIRES_APPROVAL, │                                     │
    │    approval_id, options} ───────│                                     │
    │   (ZERO protected data sent!)   │                                     │
    │                                 │◄── GET /approvals (Human Token) ────│
    │                                 │─── Approval Card (Task, Resource,   │
    │                                 │    Sensitivity, What Disclosed) ───►│
    │                                 │◄── POST /decide (ALLOW_AGG_ONCE) ───│
    │                                 │── Verify: Human Token, Session,     │
    │                                 │   Active Task, Org Policy, Expiry   │
    │                                 │── Mint ONE_TIME Grant (max_uses=1)  │
    │── retry(read_restricted) ──────►│                                     │
    │                                 │── Atomic consume ONE_TIME grant     │
    │                                 │── Execute locally + Aggregate       │
    │◄─ {decision: ALLOW_AGGREGATED,  │                                     │
    │    result: {successful:4,...}} ─│   (2nd retry requires new approval) │
```
