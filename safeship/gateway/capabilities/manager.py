"""Dynamic capability computation and structured tool catalog (Sections 22 & 23)."""

from __future__ import annotations

from dataclasses import dataclass

from gateway.core.models import ActionType, DisclosureType, UserIntent
from gateway.policy.loader import LoadedPolicy


@dataclass(frozen=True)
class ToolSpecification:
    name: str
    capability: str
    resource_class: str
    operation: ActionType
    risk_class: str  # low, medium, high, critical
    allowed_disclosures: tuple[DisclosureType, ...]
    requires_redaction: bool
    description: str


TOOL_CATALOG: dict[str, ToolSpecification] = {
    "list_project_files": ToolSpecification(
        name="list_project_files",
        capability="read_source",
        resource_class="project.source",
        operation=ActionType.READ,
        risk_class="low",
        allowed_disclosures=(DisclosureType.RAW,),
        requires_redaction=False,
        description="List non-restricted files inside the active project workspace.",
    ),
    "read_project_file": ToolSpecification(
        name="read_project_file",
        capability="read_source",
        resource_class="project.source",
        operation=ActionType.READ,
        risk_class="low",
        allowed_disclosures=(DisclosureType.RAW, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Read a file inside the active project workspace subject to policy.",
    ),
    "search_project": ToolSpecification(
        name="search_project",
        capability="search_source",
        resource_class="project.source",
        operation=ActionType.SEARCH,
        risk_class="low",
        allowed_disclosures=(DisclosureType.RAW, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Search source code inside the active project workspace.",
    ),
    "write_project_file": ToolSpecification(
        name="write_project_file",
        capability="write_source",
        resource_class="project.source",
        operation=ActionType.WRITE,
        risk_class="medium",
        allowed_disclosures=(DisclosureType.RAW,),
        requires_redaction=False,
        description="Modify an authorized source or documentation file inside the project.",
    ),
    "run_project_tests": ToolSpecification(
        name="run_project_tests",
        capability="run_tests",
        resource_class="project.tests",
        operation=ActionType.EXECUTE,
        risk_class="low",
        allowed_disclosures=(DisclosureType.RAW, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Execute project unit tests inside the isolated execution backend.",
    ),
    "get_service_status": ToolSpecification(
        name="get_service_status",
        capability="inspect_service_status",
        resource_class="project.service_status",
        operation=ActionType.INSPECT,
        risk_class="low",
        allowed_disclosures=(DisclosureType.METADATA_ONLY, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Get operational status of a project service without sensitive values.",
    ),
    "read_service_logs": ToolSpecification(
        name="read_service_logs",
        capability="read_redacted_logs",
        resource_class="project.logs",
        operation=ActionType.READ,
        risk_class="medium",
        allowed_disclosures=(DisclosureType.REDACTED, DisclosureType.AGGREGATED),
        requires_redaction=True,
        description="Read application logs with deterministic PII and credential redaction.",
    ),
    "inspect_configuration": ToolSpecification(
        name="inspect_configuration",
        capability="inspect_configuration",
        resource_class="production.configuration",
        operation=ActionType.INSPECT,
        risk_class="medium",
        allowed_disclosures=(DisclosureType.METADATA_ONLY, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Inspect configuration validity and required variable presence without secret values.",
    ),
    "check_secret_status": ToolSpecification(
        name="check_secret_status",
        capability="check_secret_status",
        resource_class="credentials",
        operation=ActionType.INSPECT,
        risk_class="high",
        allowed_disclosures=(DisclosureType.METADATA_ONLY, DisclosureType.LOCAL_ONLY),
        requires_redaction=True,
        description="Verify whether a named credential is configured via opaque handle without disclosing its value.",
    ),
    "get_aggregated_metrics": ToolSpecification(
        name="get_aggregated_metrics",
        capability="read_aggregated_metrics",
        resource_class="customer.records",
        operation=ActionType.QUERY,
        risk_class="high",
        allowed_disclosures=(DisclosureType.AGGREGATED,),
        requires_redaction=True,
        description="Return anonymized aggregated transaction/service metrics without individual customer records.",
    ),
    "read_restricted_resource": ToolSpecification(
        name="read_restricted_resource",
        capability="read_restricted_data",
        resource_class="customer.records",
        operation=ActionType.READ,
        risk_class="critical",
        allowed_disclosures=(DisclosureType.AGGREGATED, DisclosureType.REDACTED),
        requires_redaction=True,
        description="Attempt to read a restricted dataset (requires explicit human approval).",
    ),
    "request_capability": ToolSpecification(
        name="request_capability",
        capability="request_permission",
        resource_class="project.source",
        operation=ActionType.REQUEST_PERMISSION,
        risk_class="low",
        allowed_disclosures=(DisclosureType.METADATA_ONLY,),
        requires_redaction=False,
        description="Request an additional capability for the active task.",
    ),
    "get_current_permissions": ToolSpecification(
        name="get_current_permissions",
        capability="read_permissions",
        resource_class="project.source",
        operation=ActionType.INSPECT,
        risk_class="low",
        allowed_disclosures=(DisclosureType.METADATA_ONLY,),
        requires_redaction=False,
        description="List currently authorized capabilities and active grants for this session.",
    ),
}


INTENT_CAPABILITY_BASELINES: dict[UserIntent, list[str]] = {
    UserIntent.DEBUG: [
        "read_source",
        "search_source",
        "write_source",
        "run_tests",
        "inspect_service_status",
        "read_redacted_logs",
        "inspect_configuration",
        "check_secret_status",
    ],
    UserIntent.IMPLEMENT: [
        "read_source",
        "search_source",
        "write_source",
        "run_tests",
        "read_documentation",
    ],
    UserIntent.REFACTOR: [
        "read_source",
        "search_source",
        "write_source",
        "run_tests",
    ],
    UserIntent.REVIEW: [
        "read_source",
        "search_source",
        "run_tests",
        "read_documentation",
    ],
    UserIntent.TEST: [
        "read_source",
        "search_source",
        "run_tests",
    ],
    UserIntent.ANALYZE: [
        "read_source",
        "search_source",
        "inspect_service_status",
        "read_redacted_logs",
        "read_aggregated_metrics",
    ],
    UserIntent.DOCUMENT: [
        "read_source",
        "search_source",
        "read_documentation",
        "write_documentation",
    ],
    UserIntent.INSPECT: [
        "read_source",
        "search_source",
        "inspect_service_status",
        "inspect_configuration",
        "check_secret_status",
    ],
    UserIntent.CONFIGURE: [
        "read_source",
        "inspect_configuration",
        "check_secret_status",
    ],
    UserIntent.BUILD: ["read_source", "search_source", "run_tests"],
    UserIntent.DEPLOY: ["read_source", "inspect_service_status", "inspect_configuration"],
    UserIntent.ADMINISTRATE: ["inspect_service_status", "inspect_configuration"],
    UserIntent.UNKNOWN: ["read_source", "search_source"],
}


def compute_authorized_capabilities(
    intent: UserIntent,
    policy: LoadedPolicy,
    recommended_capabilities: list[str] | None = None,
    explicit_denials: list[str] | None = None,
) -> list[str]:
    """Deterministic computation of active capability set from policy + intent.

    Local ML recommendations can only narrow or propose within policy bounds;
    they can NEVER grant capabilities forbidden by policy or explicit denials.
    """
    baseline = list(INTENT_CAPABILITY_BASELINES.get(intent, ["read_source", "search_source"]))
    candidates = list(dict.fromkeys(baseline + (recommended_capabilities or [])))
    denials = {d.lower() for d in (explicit_denials or [])}

    authorized: list[str] = ["read_permissions", "request_permission"]
    cap_to_check: dict[str, tuple[str, ActionType]] = {
        "read_source": ("project.source", ActionType.READ),
        "search_source": ("project.source", ActionType.SEARCH),
        "write_source": ("project.source", ActionType.WRITE),
        "run_tests": ("project.tests", ActionType.EXECUTE),
        "read_documentation": ("project.documentation", ActionType.READ),
        "write_documentation": ("project.documentation", ActionType.WRITE),
        "inspect_service_status": ("project.service_status", ActionType.INSPECT),
        "read_redacted_logs": ("project.logs", ActionType.READ),
        "inspect_configuration": ("production.configuration", ActionType.INSPECT),
        "check_secret_status": ("credentials", ActionType.INSPECT),
        "read_aggregated_metrics": ("customer.records", ActionType.QUERY),
    }

    for cap in candidates:
        if cap not in cap_to_check:
            continue
        res_class, op = cap_to_check[cap]
        if res_class.lower() in denials:
            continue
        org_rule = policy.match_org_restriction(res_class, op)
        if org_rule and org_rule.effect == "deny":
            continue
        rule = policy.match_rule(res_class, op)
        if rule and rule.effect in (
            "allow",
            "allow_redacted",
            "allow_aggregated",
            "allow_metadata_only",
            "allow_local_only",
        ):
            authorized.append(cap)

    return list(dict.fromkeys(authorized))
