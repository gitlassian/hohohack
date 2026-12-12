# SafeShip — Policy YAML Reference

**JSON Schema:** `policies/schema.json`<br>
**Bundled Profiles:**
- `policies/default.yaml` — Balanced local coding policy (fast source/tests, redacted logs, metadata-only prod config, approval for customer records, hard deny on raw credentials, HR records, and cross-project paths).
- `policies/development.yaml` — Slightly broader local coding/staging access while preserving all organization-level hard bans.
- `policies/strict.yaml` — High-assurance fail-closed profile (`unknown_resource: deny`, `classifier_unavailable: deny`, source writes require approval, production config & customer records denied).

## Schema Structure (`version: 1`)

```yaml
version: 1
name: default
description: Human-readable policy description

defaults:
  unknown_resource: ask         # ask | deny
  restricted_data: ask          # ask | deny | allow_redacted | allow_aggregated | allow_metadata_only
  external_disclosure: deny     # deny | ask | allow_redacted | allow_aggregated
  classifier_unavailable: ask   # ask | deny
  intent_mismatch: deny         # deny | ask

sessions:
  temporary_grant_ttl_seconds: 300
  approval_ttl_seconds: 300
  require_trusted_intent: true

organization_restrictions:
  - id: org_forbid_raw_credentials
    priority: 1000
    resource: credentials
    operations: [read_raw, export, transmit]
    effect: deny
    bypass_ml: true
    reason_code: POLICY_FORBIDDEN

rules:
  - id: application_logs
    priority: 200
    resource: project.logs
    operations: [read, search]
    effect: allow_redacted
    allowed_disclosure: [redacted, aggregated]
    requires_relevance: [DIRECTLY_RELATED, SUPPORTING]
    reason_code: DISCLOSURE_RESTRICTED
```

## Valid Effects & Resulting Decisions

| Policy `effect` | `PolicyDecision` | Default `DisclosureType` |
|---|---|---|
| `allow` | `ALLOW` | `RAW` (with Layer 6 secret guardrail) |
| `allow_redacted` | `ALLOW_REDACTED` | `REDACTED` |
| `allow_aggregated` | `ALLOW_AGGREGATED` | `AGGREGATED` |
| `allow_metadata_only` | `ALLOW_METADATA_ONLY` | `METADATA_ONLY` |
| `allow_local_only` | `ALLOW_LOCAL_ONLY` | `LOCAL_ONLY` |
| `ask` | `REQUIRES_APPROVAL` | `LOCAL_ONLY` (until human approves) |
| `deny` | `DENY` | `LOCAL_ONLY` |

## Validation & Protection

- Every load (`load_policy`) validates YAML syntax and Draft 2020-12 JSON Schema, computing a 16-hex SHA-256 `policy_hash` recorded on every audit event and cache key.
- Invalid YAML or schema violations raise `PolicyValidationError` with the exact failing field path and never partially apply.
- `ResourceRegistry` classifies `safeship/policies/` and `safeship/.safeship/` as `safeship.policy`, which `org_forbid_policy_tampering` unconditionally denies to agents.
