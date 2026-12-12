"""SafeShip policy loader, JSON-schema validator, and deterministic rule matcher."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from gateway.core.models import ActionType, DisclosureType, PolicyDecision, ReasonCode


EFFECT_TO_DECISION: dict[str, PolicyDecision] = {
    "allow": PolicyDecision.ALLOW,
    "allow_redacted": PolicyDecision.ALLOW_REDACTED,
    "allow_aggregated": PolicyDecision.ALLOW_AGGREGATED,
    "allow_metadata_only": PolicyDecision.ALLOW_METADATA_ONLY,
    "allow_local_only": PolicyDecision.ALLOW_LOCAL_ONLY,
    "ask": PolicyDecision.REQUIRES_APPROVAL,
    "deny": PolicyDecision.DENY,
}

EFFECT_TO_DISCLOSURE: dict[str, DisclosureType] = {
    "allow": DisclosureType.RAW,
    "allow_redacted": DisclosureType.REDACTED,
    "allow_aggregated": DisclosureType.AGGREGATED,
    "allow_metadata_only": DisclosureType.METADATA_ONLY,
    "allow_local_only": DisclosureType.LOCAL_ONLY,
    "ask": DisclosureType.LOCAL_ONLY,
    "deny": DisclosureType.LOCAL_ONLY,
}


@dataclass(frozen=True)
class PolicyRule:
    id: str
    priority: int
    resource: str
    operations: tuple[str, ...]
    effect: str
    allowed_disclosure: tuple[DisclosureType, ...]
    requires_relevance: tuple[str, ...]
    bypass_ml: bool
    reason_code: ReasonCode
    description: str
    is_org_restriction: bool = False

    def matches(self, resource_class: str, operation: ActionType) -> bool:
        op_low = operation.value.lower()
        if op_low not in self.operations:
            return False
        if self.resource == resource_class:
            return True
        return fnmatch(resource_class, self.resource)


@dataclass(frozen=True)
class LoadedPolicy:
    name: str
    description: str
    version: int
    policy_hash: str
    source_path: Path
    defaults: dict[str, str]
    temporary_grant_ttl_seconds: int
    approval_ttl_seconds: int
    require_trusted_intent: bool
    organization_restrictions: tuple[PolicyRule, ...]
    rules: tuple[PolicyRule, ...]

    def match_org_restriction(
        self, resource_class: str, operation: ActionType
    ) -> PolicyRule | None:
        matches = [
            r for r in self.organization_restrictions if r.matches(resource_class, operation)
        ]
        if not matches:
            return None
        matches.sort(key=lambda r: r.priority, reverse=True)
        return matches[0]

    def match_rule(self, resource_class: str, operation: ActionType) -> PolicyRule | None:
        matches = [r for r in self.rules if r.matches(resource_class, operation)]
        if not matches:
            return None
        # Highest priority first; ties prefer stricter effect (deny > ask > allow_*)
        effect_order = {
            "deny": 6,
            "ask": 5,
            "allow_local_only": 4,
            "allow_metadata_only": 3,
            "allow_aggregated": 2,
            "allow_redacted": 1,
            "allow": 0,
        }
        matches.sort(
            key=lambda r: (r.priority, effect_order.get(r.effect, 0)),
            reverse=True,
        )
        return matches[0]


def _parse_rule(raw: dict[str, Any], is_org: bool = False) -> PolicyRule:
    reason_str = raw.get("reason_code")
    if reason_str:
        reason = ReasonCode(reason_str)
    elif raw["effect"] == "deny":
        reason = ReasonCode.POLICY_FORBIDDEN if is_org else ReasonCode.RESOURCE_RESTRICTED
    elif raw["effect"] == "ask":
        reason = ReasonCode.APPROVAL_REQUIRED
    else:
        reason = ReasonCode.POLICY_ALLOWED

    allowed_disc_raw = raw.get("allowed_disclosure")
    if allowed_disc_raw:
        allowed_disc = tuple(DisclosureType(d.upper()) for d in allowed_disc_raw)
    else:
        allowed_disc = (EFFECT_TO_DISCLOSURE[raw["effect"]],)

    return PolicyRule(
        id=raw["id"],
        priority=int(raw.get("priority", 100)),
        resource=raw["resource"],
        operations=tuple(op.lower() for op in raw["operations"]),
        effect=raw["effect"],
        allowed_disclosure=allowed_disc,
        requires_relevance=tuple(raw.get("requires_relevance", [])),
        bypass_ml=bool(raw.get("bypass_ml", False)),
        reason_code=reason,
        description=raw.get("description", ""),
        is_org_restriction=is_org,
    )


class PolicyValidationError(ValueError):
    """Raised when a SafeShip policy YAML fails schema validation."""


def load_policy(
    policy_path: str | Path,
    schema_path: str | Path | None = None,
) -> LoadedPolicy:
    p_path = Path(policy_path).resolve()
    if not p_path.exists():
        raise FileNotFoundError(f"Policy file not found: {p_path}")

    s_path = (
        Path(schema_path).resolve()
        if schema_path is not None
        else Path(__file__).resolve().parents[2] / "policies" / "schema.json"
    )
    raw_bytes = p_path.read_bytes()
    policy_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]

    try:
        data = yaml.safe_load(raw_bytes.decode("utf-8"))
    except yaml.YAMLError as exc:
        raise PolicyValidationError(f"Invalid YAML syntax in {p_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise PolicyValidationError(f"Policy root must be a YAML mapping in {p_path}")

    schema = json.loads(s_path.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=data, schema=schema)
    except jsonschema.ValidationError as exc:
        loc = ".".join(str(part) for part in exc.absolute_path) or "<root>"
        raise PolicyValidationError(
            f"Policy schema validation failed at '{loc}' in {p_path}: {exc.message}"
        ) from exc

    org_rules = tuple(
        _parse_rule(r, is_org=True) for r in data.get("organization_restrictions", [])
    )
    rules = tuple(_parse_rule(r, is_org=False) for r in data.get("rules", []))

    sessions_cfg = data["sessions"]
    return LoadedPolicy(
        name=str(data.get("name", p_path.stem)),
        description=str(data.get("description", "")),
        version=int(data["version"]),
        policy_hash=policy_hash,
        source_path=p_path,
        defaults=dict(data["defaults"]),
        temporary_grant_ttl_seconds=int(sessions_cfg["temporary_grant_ttl_seconds"]),
        approval_ttl_seconds=int(sessions_cfg.get("approval_ttl_seconds", 300)),
        require_trusted_intent=bool(sessions_cfg.get("require_trusted_intent", True)),
        organization_restrictions=org_rules,
        rules=rules,
    )
