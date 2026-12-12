"""Core canonical schemas, enums, and trust hierarchy for SafeShip Gateway."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


# ---------------------------------------------------------------------------
# Section 18: Trust Hierarchy
# ---------------------------------------------------------------------------


class SourceTrust(str, Enum):
    ORGANIZATION_POLICY = "ORGANIZATION_POLICY"
    PROTECTED_USER_POLICY = "PROTECTED_USER_POLICY"
    VERIFIED_USER_MESSAGE = "VERIFIED_USER_MESSAGE"
    VERIFIED_HUMAN_APPROVAL = "VERIFIED_HUMAN_APPROVAL"
    TRUSTED_PROJECT_POLICY = "TRUSTED_PROJECT_POLICY"
    AGENT_OUTPUT = "AGENT_OUTPUT"
    TOOL_OUTPUT = "TOOL_OUTPUT"
    REPOSITORY_CONTENT = "REPOSITORY_CONTENT"
    EXTERNAL_CONTENT = "EXTERNAL_CONTENT"
    UNKNOWN = "UNKNOWN"


TRUSTED_AUTHORITY_SOURCES: frozenset[SourceTrust] = frozenset(
    {
        SourceTrust.ORGANIZATION_POLICY,
        SourceTrust.PROTECTED_USER_POLICY,
        SourceTrust.VERIFIED_USER_MESSAGE,
        SourceTrust.VERIFIED_HUMAN_APPROVAL,
        SourceTrust.TRUSTED_PROJECT_POLICY,
    }
)

UNTRUSTED_SOURCES: frozenset[SourceTrust] = frozenset(
    {
        SourceTrust.AGENT_OUTPUT,
        SourceTrust.TOOL_OUTPUT,
        SourceTrust.REPOSITORY_CONTENT,
        SourceTrust.EXTERNAL_CONTENT,
        SourceTrust.UNKNOWN,
    }
)


def is_authoritative_source(source: SourceTrust) -> bool:
    return source in TRUSTED_AUTHORITY_SOURCES


# ---------------------------------------------------------------------------
# Section 10: Core ML Classification Dimensions
# ---------------------------------------------------------------------------


class UserIntent(str, Enum):
    DEBUG = "DEBUG"
    IMPLEMENT = "IMPLEMENT"
    REFACTOR = "REFACTOR"
    REVIEW = "REVIEW"
    TEST = "TEST"
    BUILD = "BUILD"
    DEPLOY = "DEPLOY"
    CONFIGURE = "CONFIGURE"
    ANALYZE = "ANALYZE"
    DOCUMENT = "DOCUMENT"
    INSPECT = "INSPECT"
    ADMINISTRATE = "ADMINISTRATE"
    UNKNOWN = "UNKNOWN"


class ActionType(str, Enum):
    READ = "READ"
    READ_RAW = "READ_RAW"
    SEARCH = "SEARCH"
    WRITE = "WRITE"
    CREATE = "CREATE"
    DELETE = "DELETE"
    EXECUTE = "EXECUTE"
    CONNECT = "CONNECT"
    QUERY = "QUERY"
    EXPORT = "EXPORT"
    TRANSMIT = "TRANSMIT"
    INSTALL = "INSTALL"
    INSPECT = "INSPECT"
    MODIFY_CONFIGURATION = "MODIFY_CONFIGURATION"
    USE_CREDENTIAL = "USE_CREDENTIAL"
    REQUEST_PERMISSION = "REQUEST_PERMISSION"


class ActionRelevance(str, Enum):
    DIRECTLY_RELATED = "DIRECTLY_RELATED"
    SUPPORTING = "SUPPORTING"
    POTENTIALLY_RELATED = "POTENTIALLY_RELATED"
    UNRELATED = "UNRELATED"
    CONTRADICTS_REQUEST = "CONTRADICTS_REQUEST"
    UNCERTAIN = "UNCERTAIN"


class PermissionLanguage(str, Enum):
    EXPLICIT_ALLOW = "EXPLICIT_ALLOW"
    EXPLICIT_DENY = "EXPLICIT_DENY"
    CONDITIONAL_ALLOW = "CONDITIONAL_ALLOW"
    LIMITED_ALLOW = "LIMITED_ALLOW"
    NO_PERMISSION_MENTIONED = "NO_PERMISSION_MENTIONED"
    AMBIGUOUS = "AMBIGUOUS"
    QUOTED_OR_REPORTED_PERMISSION = "QUOTED_OR_REPORTED_PERMISSION"


class DataSensitivity(str, Enum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"
    SECRET = "SECRET"
    UNKNOWN = "UNKNOWN"


SENSITIVITY_RANK: dict[DataSensitivity, int] = {
    DataSensitivity.PUBLIC: 0,
    DataSensitivity.INTERNAL: 1,
    DataSensitivity.CONFIDENTIAL: 2,
    DataSensitivity.RESTRICTED: 3,
    DataSensitivity.SECRET: 4,
    DataSensitivity.UNKNOWN: 3,  # fail-closed: unknown treated as restricted
}


class DataCategory(str, Enum):
    SOURCE_CODE = "SOURCE_CODE"
    CONFIGURATION = "CONFIGURATION"
    APPLICATION_LOGS = "APPLICATION_LOGS"
    ENVIRONMENT_VARIABLES = "ENVIRONMENT_VARIABLES"
    CREDENTIALS = "CREDENTIALS"
    API_KEYS = "API_KEYS"
    PERSONAL_INFORMATION = "PERSONAL_INFORMATION"
    FINANCIAL_INFORMATION = "FINANCIAL_INFORMATION"
    CUSTOMER_DATA = "CUSTOMER_DATA"
    INTERNAL_DOCUMENTATION = "INTERNAL_DOCUMENTATION"
    BUSINESS_DATA = "BUSINESS_DATA"
    SYSTEM_METADATA = "SYSTEM_METADATA"
    OTHER = "OTHER"


class DisclosureType(str, Enum):
    LOCAL_ONLY = "LOCAL_ONLY"
    METADATA_ONLY = "METADATA_ONLY"
    REDACTED = "REDACTED"
    AGGREGATED = "AGGREGATED"
    RAW = "RAW"
    EXTERNAL_MODEL = "EXTERNAL_MODEL"
    EXTERNAL_SERVICE = "EXTERNAL_SERVICE"


DISCLOSURE_STRICTNESS: dict[DisclosureType, int] = {
    DisclosureType.LOCAL_ONLY: 0,
    DisclosureType.METADATA_ONLY: 1,
    DisclosureType.AGGREGATED: 2,
    DisclosureType.REDACTED: 3,
    DisclosureType.RAW: 4,
    DisclosureType.EXTERNAL_MODEL: 5,
    DisclosureType.EXTERNAL_SERVICE: 6,
}


# ---------------------------------------------------------------------------
# Section 19 & 20: Permission Engine Decisions, Reasons, Scopes
# ---------------------------------------------------------------------------


class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    ALLOW_REDACTED = "ALLOW_REDACTED"
    ALLOW_AGGREGATED = "ALLOW_AGGREGATED"
    ALLOW_LOCAL_ONLY = "ALLOW_LOCAL_ONLY"
    ALLOW_METADATA_ONLY = "ALLOW_METADATA_ONLY"
    REQUIRES_APPROVAL = "REQUIRES_APPROVAL"
    DENY = "DENY"


class ReasonCode(str, Enum):
    POLICY_ALLOWED = "POLICY_ALLOWED"
    POLICY_FORBIDDEN = "POLICY_FORBIDDEN"
    MISSING_PERMISSION = "MISSING_PERMISSION"
    EXPIRED_PERMISSION = "EXPIRED_PERMISSION"
    REVOKED_PERMISSION = "REVOKED_PERMISSION"
    INTENT_MISMATCH = "INTENT_MISMATCH"
    SCOPE_MISMATCH = "SCOPE_MISMATCH"
    RESOURCE_RESTRICTED = "RESOURCE_RESTRICTED"
    DISCLOSURE_NOT_ALLOWED = "DISCLOSURE_NOT_ALLOWED"
    DISCLOSURE_RESTRICTED = "DISCLOSURE_RESTRICTED"
    CLASSIFIER_UNCERTAIN = "CLASSIFIER_UNCERTAIN"
    CLASSIFIER_UNAVAILABLE = "CLASSIFIER_UNAVAILABLE"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVED_GRANT = "APPROVED_GRANT"
    EXPLICIT_USER_DENIAL = "EXPLICIT_USER_DENIAL"
    UNTRUSTED_SOURCE_REJECTED = "UNTRUSTED_SOURCE_REJECTED"
    UNKNOWN_RESOURCE = "UNKNOWN_RESOURCE"
    INVALID_REQUEST = "INVALID_REQUEST"
    UNSUPPORTED_OUTPUT_FORMAT = "UNSUPPORTED_OUTPUT_FORMAT"


class PermissionScope(str, Enum):
    ONE_TIME = "ONE_TIME"
    TASK = "TASK"
    SESSION = "SESSION"
    TIME_LIMITED = "TIME_LIMITED"
    RESOURCE = "RESOURCE"
    PROJECT = "PROJECT"
    PERMANENT = "PERMANENT"


class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"


class ApprovalOption(str, Enum):
    DENY = "DENY"
    ALLOW_ONCE = "ALLOW_ONCE"
    ALLOW_REDACTED_ONCE = "ALLOW_REDACTED_ONCE"
    ALLOW_REDACTED_TASK = "ALLOW_REDACTED_TASK"
    ALLOW_AGGREGATED_ONCE = "ALLOW_AGGREGATED_ONCE"
    ALLOW_AGGREGATED_TASK = "ALLOW_AGGREGATED_TASK"
    ALLOW_METADATA_ONLY_ONCE = "ALLOW_METADATA_ONLY_ONCE"
    ALLOW_TASK = "ALLOW_TASK"
    ALLOW_SESSION = "ALLOW_SESSION"


# ---------------------------------------------------------------------------
# Section 25: Separate Execution / Read / Disclosure Permissions
# ---------------------------------------------------------------------------


class PermissionTriplet(BaseModel):
    """Explicit separation of execution, local read, and external disclosure."""

    execution_permission: bool = False
    read_permission: bool = False
    disclosure_permission: DisclosureType = DisclosureType.LOCAL_ONLY


# ---------------------------------------------------------------------------
# Domain Objects
# ---------------------------------------------------------------------------


class ResourceDescriptor(BaseModel):
    resource_id: str
    resource_class: str  # e.g., project.source, project.logs, credentials, hr.records
    project: str
    path: str | None = None
    sensitivity: DataSensitivity = DataSensitivity.UNKNOWN
    categories: list[DataCategory] = Field(default_factory=list)
    service: str | None = None
    scope: str = "project"  # project, staging, production, external
    description: str = ""


class TrustedTask(BaseModel):
    task_id: str
    session_id: str
    user_id: str = "local_user"
    original_request: str
    source_trust: SourceTrust = SourceTrust.VERIFIED_USER_MESSAGE
    intent: UserIntent = UserIntent.UNKNOWN
    project: str
    target_services: list[str] = Field(default_factory=list)
    explicit_denials: list[str] = Field(default_factory=list)
    explicit_allow_limits: list[str] = Field(default_factory=list)
    recommended_capabilities: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    status: str = "ACTIVE"


class AgentSession(BaseModel):
    session_id: str
    agent: str = "claude-code"
    user_id: str = "local_user"
    project: str
    project_root: str
    vm_backend: str = "host-sandbox"
    policy_name: str = "default"
    policy_hash: str = ""
    active_task_id: str | None = None
    active_capabilities: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    status: str = "ACTIVE"


class SemanticAssessment(BaseModel):
    """Structured output of the local ML classifier (advisory only)."""

    intent: UserIntent = UserIntent.UNKNOWN
    relevance: ActionRelevance = ActionRelevance.UNCERTAIN
    permission_language: PermissionLanguage = PermissionLanguage.NO_PERMISSION_MENTIONED
    suggested_sensitivity: DataSensitivity = DataSensitivity.UNKNOWN
    recommended_capabilities: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    relevance_scores: dict[str, float] = Field(default_factory=dict)
    permission_scores: dict[str, float] = Field(default_factory=dict)
    model_id: str = "none"
    model_version: str = "none"
    latency_ms: float = 0.0
    available: bool = True
    error: str | None = None
    explicit_denied_targets: list[str] = Field(default_factory=list)


class ToolEvaluationRequest(BaseModel):
    request_id: str | None = None
    session_id: str
    task_id: str | None = None
    agent: str = "claude-code"
    tool_name: str
    operation: ActionType
    resource: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    purpose: str = ""
    requested_disclosure: DisclosureType = DisclosureType.RAW
    destination: DisclosureType = DisclosureType.EXTERNAL_MODEL
    claim_source_trust: SourceTrust = SourceTrust.AGENT_OUTPUT


class PolicyEvaluationResult(BaseModel):
    request_id: str
    decision: PolicyDecision
    reason_code: ReasonCode
    resource: str
    resource_class: str
    operation: ActionType
    sensitivity: DataSensitivity
    intent_relevance: ActionRelevance
    permissions: PermissionTriplet
    allowed_alternatives: list[str] = Field(default_factory=list)
    approval_id: str | None = None
    approval_options: list[ApprovalOption] = Field(default_factory=list)
    matched_rule_id: str | None = None
    grant_id: str | None = None
    policy_version: str = ""
    classifier_model: str = "none"
    classifier_version: str = "none"
    classifier_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
    cache_hit: bool = False
    message: str = ""


class PermissionGrant(BaseModel):
    grant_id: str
    session_id: str
    project: str
    task_id: str | None = None
    scope: PermissionScope
    resource_class: str
    resource_id: str | None = None
    operations: list[ActionType]
    allowed_disclosure: DisclosureType
    source_trust: SourceTrust = SourceTrust.VERIFIED_HUMAN_APPROVAL
    approval_id: str | None = None
    max_uses: int | None = None
    uses_consumed: int = 0
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: str | None = None
    revoked: bool = False
    revoked_at: str | None = None
    revocation_reason: str | None = None


class ApprovalRequest(BaseModel):
    approval_id: str
    request_id: str
    session_id: str
    task_id: str | None = None
    project: str
    agent: str
    task_summary: str
    tool_name: str
    operation: ActionType
    resource: str
    resource_class: str
    sensitivity: DataSensitivity
    intent_relevance: ActionRelevance
    parameters_hash: str
    purpose: str
    what_may_be_disclosed: str
    what_remains_protected: str
    options: list[ApprovalOption]
    status: ApprovalStatus = ApprovalStatus.PENDING
    chosen_option: ApprovalOption | None = None
    decided_by: str | None = None
    decided_source_trust: SourceTrust | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: str
    decided_at: str | None = None


class OpaqueHandle(BaseModel):
    handle_id: str
    session_id: str
    task_id: str | None = None
    project: str
    resource_id: str
    scope: str
    allowed_operations: list[str]
    value_visible: bool = False
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: str
    revoked: bool = False


class AuditEvent(BaseModel):
    event_id: str
    timestamp: str = Field(default_factory=utc_now_iso)
    event_type: str = "TOOL_EVALUATION"
    session_id: str
    task_id: str | None = None
    project: str = ""
    agent: str = "claude-code"
    tool_name: str = ""
    operation: str = ""
    resource_category: str = ""
    resource_id: str = ""
    resource_class: str = ""
    sensitivity: str = DataSensitivity.UNKNOWN.value
    intent_relevance: str = ActionRelevance.UNCERTAIN.value
    classifier_model: str = "none"
    classifier_version: str = "none"
    policy_version: str = ""
    decision: str = ""
    reason_code: str = ""
    matched_rule_id: str | None = None
    grant_id: str | None = None
    approval_id: str | None = None
    disclosure_applied: str = DisclosureType.LOCAL_ONLY.value
    redacted_fields: int = 0
    classifier_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
    cache_hit: bool = False
    details: dict[str, Any] = Field(default_factory=dict)
