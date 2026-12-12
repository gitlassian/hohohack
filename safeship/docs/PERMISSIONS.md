# SafeShip — Permission Model & Scoped Grants Reference

## 1. Three Orthogonal Permissions (Section 25)

SafeShip never collapses authorization into a single boolean. Every `PolicyEvaluationResult` computes an explicit `PermissionTriplet`:

1. **`execution_permission` (`bool`)**: May the local broker execute the structured operation at all?
2. **`read_permission` (`bool`)**: May the local broker read the underlying local resource inside the trusted host TCB?
3. **`disclosure_permission` (`DisclosureType`)**: In what form may any output cross the disclosure boundary to the agent and external model?
   - `LOCAL_ONLY` — used locally inside Gateway only (e.g., verifying credential presence via opaque handle).
   - `METADATA_ONLY` — structural keys/validity only (e.g., `configuration_valid: false`, `missing_required_variables: [...]`).
   - `AGGREGATED` — strictly anonymized counts/breakdowns (`successful: 4, failed: 3, pending: 1`).
   - `REDACTED` — deterministic Layer 1–6 secret & PII scrubbing applied before return.
   - `RAW` — raw text permitted (only for non-secret source/tests/docs; Layer 6 still scrubs accidental embedded credentials).

---

## 2. Trust Hierarchy (`SourceTrust`, Section 18)

| Source | Authoritative? | Allowed Capabilities |
|---|---|---|
| `ORGANIZATION_POLICY` | Yes (Highest) | Non-overridable denials (raw credentials, policy writes, cross-project reads) |
| `PROTECTED_USER_POLICY` | Yes | Local policy YAML rules and fail-closed defaults |
| `VERIFIED_USER_MESSAGE` | Yes (Scoped) | Registers trusted task, intent, and explicit user denials (via `X-SafeShip-Human-Token`) |
| `VERIFIED_HUMAN_APPROVAL` | Yes (Scoped) | Resolves pending approval cards into scoped grants; revokes grants |
| `TRUSTED_PROJECT_POLICY` | Yes (Explicit opt-in) | Project-scoped rules protected from agent writes |
| `AGENT_OUTPUT`, `TOOL_OUTPUT`, `REPOSITORY_CONTENT`, `EXTERNAL_CONTENT`, `UNKNOWN` | **NO** | **Cannot** register trusted tasks, create/expand grants, approve requests, or modify policies |

---

## 3. Supported Permission Scopes (Section 20)

| Scope | Lifetime & Boundary | Consumption | Precedence |
|---|---|---|---|
| `ONE_TIME` | Single `(session_id, project, task_id, resource, operation)` | Atomically consumed (`BEGIN IMMEDIATE`, `max_uses=1`) | 1 (Highest) |
| `TASK` | Active `task_id` inside `session_id`; auto-revoked on task change | Multi-use until task switch, revocation, or TTL | 2 |
| `SESSION` | Active `session_id` inside `project` | Multi-use until session end, revocation, or TTL | 3 |
| `TIME_LIMITED` | Active until `expires_at` inside `session_id` | Multi-use until expiry or revocation | 4 |
| `RESOURCE` | Bound to explicit `resource_id` inside `session_id` | Multi-use until expiry or revocation | 5 |
| `PROJECT` | Scoped strictly to `project` (never bleeds to other projects) | Multi-use until expiry or revocation | 6 |
| `PERMANENT` | Explicit protected user config only (never default) | Multi-use until explicitly revoked | 7 |

---

## 4. Deterministic Evaluation Precedence

1. **Organization Restrictions (`organization_restrictions`)** — Always wins; cannot be overridden by ML, user prompt, or human approval.
2. **Explicit User Denials (`TrustedTask.explicit_denials`)** — Verified negative instructions block matching resources immediately (`EXPLICIT_USER_DENIAL`).
3. **Hard Policy `deny` Rules** — Deterministic deny (`RESOURCE_RESTRICTED` / `INTENT_MISMATCH`).
4. **Verified Valid Scoped Grants** — Atomic SQLite lookup strictly enforcing session, project, task, resource, operation, expiry, and revocation.
5. **Unknown Resource Default** — Fail closed (`unknown_resource: ask | deny`).
6. **Low-Risk Fast Path (`bypass_ml: true`) & Warm Cache** — Sub-2ms resolution for routine project source reads & tests.
7. **Local ML Semantic Analysis** — Advises on `relevance` and `permission_language`; fails closed on unavailable/timeout/invalid/uncertain (`CLASSIFIER_UNAVAILABLE`, `CLASSIFIER_UNCERTAIN`), denies `UNRELATED`/`CONTRADICTS_REQUEST` (`INTENT_MISMATCH`), rejects `QUOTED_OR_REPORTED_PERMISSION`, and **never** overrides policy `ask` to `allow`.
