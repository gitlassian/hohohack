"""SQLite WAL-backed state store for SafeShip sessions, trusted tasks,
scoped grants, human approvals, opaque handles, and audit events.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from gateway.core.models import (
    ActionType,
    AgentSession,
    ApprovalOption,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    DisclosureType,
    OpaqueHandle,
    PermissionGrant,
    PermissionScope,
    SourceTrust,
    TrustedTask,
    utc_now,
    utc_now_iso,
)
from gateway.redaction.engine import scrub_audit_details


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    user_id TEXT NOT NULL,
    project TEXT NOT NULL,
    project_root TEXT NOT NULL,
    vm_backend TEXT NOT NULL,
    policy_name TEXT NOT NULL,
    policy_hash TEXT NOT NULL,
    active_task_id TEXT,
    active_capabilities_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    original_request TEXT NOT NULL,
    source_trust TEXT NOT NULL,
    intent TEXT NOT NULL,
    project TEXT NOT NULL,
    target_services_json TEXT NOT NULL,
    explicit_denials_json TEXT NOT NULL,
    explicit_allow_limits_json TEXT NOT NULL,
    recommended_capabilities_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grants (
    grant_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    project TEXT NOT NULL,
    task_id TEXT,
    scope TEXT NOT NULL,
    resource_class TEXT NOT NULL,
    resource_id TEXT,
    operations_json TEXT NOT NULL,
    allowed_disclosure TEXT NOT NULL,
    source_trust TEXT NOT NULL,
    approval_id TEXT,
    max_uses INTEGER,
    uses_consumed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    revoked_at TEXT,
    revocation_reason TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    task_id TEXT,
    project TEXT NOT NULL,
    agent TEXT NOT NULL,
    task_summary TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    operation TEXT NOT NULL,
    resource TEXT NOT NULL,
    resource_class TEXT NOT NULL,
    sensitivity TEXT NOT NULL,
    intent_relevance TEXT NOT NULL,
    parameters_hash TEXT NOT NULL,
    purpose TEXT NOT NULL,
    what_may_be_disclosed TEXT NOT NULL,
    what_remains_protected TEXT NOT NULL,
    options_json TEXT NOT NULL,
    status TEXT NOT NULL,
    chosen_option TEXT,
    decided_by TEXT,
    decided_source_trust TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS opaque_handles (
    handle_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    task_id TEXT,
    project TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    allowed_operations_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    session_id TEXT NOT NULL,
    task_id TEXT,
    project TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    operation TEXT NOT NULL,
    resource_category TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    resource_class TEXT NOT NULL,
    sensitivity TEXT NOT NULL,
    intent_relevance TEXT NOT NULL,
    classifier_model TEXT NOT NULL,
    classifier_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    matched_rule_id TEXT,
    grant_id TEXT,
    approval_id TEXT,
    disclosure_applied TEXT NOT NULL,
    redacted_fields INTEGER NOT NULL,
    classifier_latency_ms REAL NOT NULL,
    total_latency_ms REAL NOT NULL,
    cache_hit INTEGER NOT NULL,
    details_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_grants_session_project ON grants(session_id, project, revoked);
CREATE INDEX IF NOT EXISTS idx_approvals_session_status ON approvals(session_id, status);
CREATE INDEX IF NOT EXISTS idx_audit_session_time ON audit_events(session_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_decision ON audit_events(decision);
"""


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class StateStore:
    """Thread-safe SQLite store for all SafeShip runtime state."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def save_session(self, session: AgentSession) -> AgentSession:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO sessions (
                    session_id, agent, user_id, project, project_root, vm_backend,
                    policy_name, policy_hash, active_task_id, active_capabilities_json,
                    created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.session_id,
                    session.agent,
                    session.user_id,
                    session.project,
                    session.project_root,
                    session.vm_backend,
                    session.policy_name,
                    session.policy_hash,
                    session.active_task_id,
                    json.dumps(session.active_capabilities),
                    session.created_at,
                    session.status,
                ),
            )
        return session

    def get_session(self, session_id: str) -> AgentSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_session(row)

    def list_sessions(self, status: str | None = None) -> list[AgentSession]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM sessions WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM sessions ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_session(r) for r in rows]

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> AgentSession:
        return AgentSession(
            session_id=row["session_id"],
            agent=row["agent"],
            user_id=row["user_id"],
            project=row["project"],
            project_root=row["project_root"],
            vm_backend=row["vm_backend"],
            policy_name=row["policy_name"],
            policy_hash=row["policy_hash"],
            active_task_id=row["active_task_id"],
            active_capabilities=json.loads(row["active_capabilities_json"]),
            created_at=row["created_at"],
            status=row["status"],
        )

    # ------------------------------------------------------------------
    # Trusted Tasks
    # ------------------------------------------------------------------

    def save_task(self, task: TrustedTask) -> TrustedTask:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO tasks (
                    task_id, session_id, user_id, original_request, source_trust,
                    intent, project, target_services_json, explicit_denials_json,
                    explicit_allow_limits_json, recommended_capabilities_json,
                    created_at, updated_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.session_id,
                    task.user_id,
                    task.original_request,
                    task.source_trust.value,
                    task.intent.value,
                    task.project,
                    json.dumps(task.target_services),
                    json.dumps(task.explicit_denials),
                    json.dumps(task.explicit_allow_limits),
                    json.dumps(task.recommended_capabilities),
                    task.created_at,
                    task.updated_at,
                    task.status,
                ),
            )
        return task

    def get_task(self, task_id: str) -> TrustedTask | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_task(row)

    def get_active_task(self, session_id: str) -> TrustedTask | None:
        sess = self.get_session(session_id)
        if sess is None or not sess.active_task_id:
            return None
        task = self.get_task(sess.active_task_id)
        if task and task.status == "ACTIVE":
            return task
        return None

    def list_tasks(self, session_id: str | None = None) -> list[TrustedTask]:
        with self._lock:
            if session_id:
                rows = self._conn.execute(
                    "SELECT * FROM tasks WHERE session_id = ? ORDER BY created_at DESC",
                    (session_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tasks ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_task(r) for r in rows]

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TrustedTask:
        return TrustedTask(
            task_id=row["task_id"],
            session_id=row["session_id"],
            user_id=row["user_id"],
            original_request=row["original_request"],
            source_trust=SourceTrust(row["source_trust"]),
            intent=row["intent"],
            project=row["project"],
            target_services=json.loads(row["target_services_json"]),
            explicit_denials=json.loads(row["explicit_denials_json"]),
            explicit_allow_limits=json.loads(row["explicit_allow_limits_json"]),
            recommended_capabilities=json.loads(row["recommended_capabilities_json"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            status=row["status"],
        )

    # ------------------------------------------------------------------
    # Permission Grants (with atomic ONE_TIME consumption)
    # ------------------------------------------------------------------

    def save_grant(self, grant: PermissionGrant) -> PermissionGrant:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO grants (
                    grant_id, session_id, project, task_id, scope,
                    resource_class, resource_id, operations_json, allowed_disclosure,
                    source_trust, approval_id, max_uses, uses_consumed,
                    created_at, expires_at, revoked, revoked_at, revocation_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    grant.grant_id,
                    grant.session_id,
                    grant.project,
                    grant.task_id,
                    grant.scope.value,
                    grant.resource_class,
                    grant.resource_id,
                    json.dumps([op.value for op in grant.operations]),
                    grant.allowed_disclosure.value,
                    grant.source_trust.value,
                    grant.approval_id,
                    grant.max_uses,
                    grant.uses_consumed,
                    grant.created_at,
                    grant.expires_at,
                    1 if grant.revoked else 0,
                    grant.revoked_at,
                    grant.revocation_reason,
                ),
            )
        return grant

    def list_grants(
        self,
        session_id: str | None = None,
        project: str | None = None,
        active_only: bool = False,
    ) -> list[PermissionGrant]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if project:
            clauses.append("project = ?")
            params.append(project)
        if active_only:
            clauses.append("revoked = 0")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM grants {where} ORDER BY created_at DESC", params
            ).fetchall()
        grants = [self._row_to_grant(r) for r in rows]
        if active_only:
            now = utc_now()
            out: list[PermissionGrant] = []
            for g in grants:
                exp = _parse_iso(g.expires_at)
                if exp is not None and exp <= now:
                    continue
                if g.max_uses is not None and g.uses_consumed >= g.max_uses:
                    continue
                out.append(g)
            return out
        return grants

    def find_and_consume_grant(
        self,
        *,
        session_id: str,
        project: str,
        task_id: str | None,
        resource_class: str,
        resource_id: str,
        operation: ActionType,
        consume: bool = True,
    ) -> tuple[PermissionGrant | None, str | None]:
        """Atomically look up the highest-precedence valid grant and consume one-time uses.

        Returns (grant, failure_hint) where failure_hint can be 'EXPIRED_PERMISSION' or 'REVOKED_PERMISSION'.
        Strictly enforces project and session boundaries!
        """
        scope_precedence = {
            PermissionScope.ONE_TIME: 0,
            PermissionScope.TASK: 1,
            PermissionScope.SESSION: 2,
            PermissionScope.TIME_LIMITED: 3,
            PermissionScope.RESOURCE: 4,
            PermissionScope.PROJECT: 5,
            PermissionScope.PERMANENT: 6,
        }
        now = utc_now()
        failure_hint: str | None = None

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    """
                    SELECT * FROM grants
                    WHERE project = ?
                      AND resource_class = ?
                    ORDER BY created_at DESC
                    """,
                    (project, resource_class),
                ).fetchall()

                candidates: list[PermissionGrant] = []
                for r in rows:
                    g = self._row_to_grant(r)
                    # Scope isolation checks
                    if g.scope in (
                        PermissionScope.ONE_TIME,
                        PermissionScope.TASK,
                        PermissionScope.SESSION,
                        PermissionScope.TIME_LIMITED,
                        PermissionScope.RESOURCE,
                    ):
                        if g.session_id != session_id:
                            continue
                    if g.scope == PermissionScope.TASK:
                        if not task_id or g.task_id != task_id:
                            continue
                    if g.resource_id and g.resource_id != resource_id:
                        continue
                    if operation not in g.operations:
                        continue

                    if g.revoked:
                        failure_hint = "REVOKED_PERMISSION"
                        continue
                    exp = _parse_iso(g.expires_at)
                    if exp is not None and exp <= now:
                        failure_hint = "EXPIRED_PERMISSION"
                        continue
                    if g.max_uses is not None and g.uses_consumed >= g.max_uses:
                        failure_hint = "EXPIRED_PERMISSION"
                        continue

                    candidates.append(g)

                if not candidates:
                    self._conn.execute("COMMIT")
                    return None, failure_hint

                candidates.sort(key=lambda g: scope_precedence.get(g.scope, 99))
                selected = candidates[0]

                if consume and selected.max_uses is not None:
                    new_uses = selected.uses_consumed + 1
                    cur = self._conn.execute(
                        """
                        UPDATE grants
                        SET uses_consumed = ?
                        WHERE grant_id = ? AND uses_consumed = ? AND revoked = 0
                        """,
                        (new_uses, selected.grant_id, selected.uses_consumed),
                    )
                    if cur.rowcount != 1:
                        self._conn.execute("ROLLBACK")
                        return None, "EXPIRED_PERMISSION"
                    selected = selected.model_copy(update={"uses_consumed": new_uses})

                self._conn.execute("COMMIT")
                return selected, None
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def revoke_grant(self, grant_id: str, reason: str = "User revoked permission") -> bool:
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE grants
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE grant_id = ? AND revoked = 0
                """,
                (utc_now_iso(), reason, grant_id),
            )
            return cur.rowcount > 0

    def revoke_task_grants(self, session_id: str, task_id: str, reason: str = "Task changed") -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE grants
                SET revoked = 1, revoked_at = ?, revocation_reason = ?
                WHERE session_id = ? AND task_id = ? AND scope IN ('TASK', 'ONE_TIME') AND revoked = 0
                """,
                (utc_now_iso(), reason, session_id, task_id),
            )
            return cur.rowcount

    @staticmethod
    def _row_to_grant(row: sqlite3.Row) -> PermissionGrant:
        return PermissionGrant(
            grant_id=row["grant_id"],
            session_id=row["session_id"],
            project=row["project"],
            task_id=row["task_id"],
            scope=PermissionScope(row["scope"]),
            resource_class=row["resource_class"],
            resource_id=row["resource_id"],
            operations=[ActionType(op) for op in json.loads(row["operations_json"])],
            allowed_disclosure=DisclosureType(row["allowed_disclosure"]),
            source_trust=SourceTrust(row["source_trust"]),
            approval_id=row["approval_id"],
            max_uses=row["max_uses"],
            uses_consumed=int(row["uses_consumed"]),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            revoked=bool(row["revoked"]),
            revoked_at=row["revoked_at"],
            revocation_reason=row["revocation_reason"],
        )

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    def save_approval(self, approval: ApprovalRequest) -> ApprovalRequest:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO approvals (
                    approval_id, request_id, session_id, task_id, project, agent,
                    task_summary, tool_name, operation, resource, resource_class,
                    sensitivity, intent_relevance, parameters_hash, purpose,
                    what_may_be_disclosed, what_remains_protected, options_json,
                    status, chosen_option, decided_by, decided_source_trust,
                    created_at, expires_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval.approval_id,
                    approval.request_id,
                    approval.session_id,
                    approval.task_id,
                    approval.project,
                    approval.agent,
                    approval.task_summary,
                    approval.tool_name,
                    approval.operation.value,
                    approval.resource,
                    approval.resource_class,
                    approval.sensitivity.value,
                    approval.intent_relevance.value,
                    approval.parameters_hash,
                    approval.purpose,
                    approval.what_may_be_disclosed,
                    approval.what_remains_protected,
                    json.dumps([o.value for o in approval.options]),
                    approval.status.value,
                    approval.chosen_option.value if approval.chosen_option else None,
                    approval.decided_by,
                    approval.decided_source_trust.value if approval.decided_source_trust else None,
                    approval.created_at,
                    approval.expires_at,
                    approval.decided_at,
                ),
            )
        return approval

    def get_approval(self, approval_id: str) -> ApprovalRequest | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_approval(row)

    def list_approvals(
        self,
        session_id: str | None = None,
        status: ApprovalStatus | None = None,
    ) -> list[ApprovalRequest]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status:
            clauses.append("status = ?")
            params.append(status.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM approvals {where} ORDER BY created_at DESC", params
            ).fetchall()
        return [self._row_to_approval(r) for r in rows]

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> ApprovalRequest:
        return ApprovalRequest(
            approval_id=row["approval_id"],
            request_id=row["request_id"],
            session_id=row["session_id"],
            task_id=row["task_id"],
            project=row["project"],
            agent=row["agent"],
            task_summary=row["task_summary"],
            tool_name=row["tool_name"],
            operation=ActionType(row["operation"]),
            resource=row["resource"],
            resource_class=row["resource_class"],
            sensitivity=row["sensitivity"],
            intent_relevance=row["intent_relevance"],
            parameters_hash=row["parameters_hash"],
            purpose=row["purpose"],
            what_may_be_disclosed=row["what_may_be_disclosed"],
            what_remains_protected=row["what_remains_protected"],
            options=[ApprovalOption(o) for o in json.loads(row["options_json"])],
            status=ApprovalStatus(row["status"]),
            chosen_option=ApprovalOption(row["chosen_option"]) if row["chosen_option"] else None,
            decided_by=row["decided_by"],
            decided_source_trust=(
                SourceTrust(row["decided_source_trust"]) if row["decided_source_trust"] else None
            ),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            decided_at=row["decided_at"],
        )

    # ------------------------------------------------------------------
    # Opaque Handles (Section 24)
    # ------------------------------------------------------------------

    def issue_opaque_handle(
        self,
        *,
        session_id: str,
        task_id: str | None,
        project: str,
        resource_id: str,
        scope: str,
        allowed_operations: list[str],
        ttl_seconds: int = 300,
    ) -> OpaqueHandle:
        now = utc_now()
        handle = OpaqueHandle(
            handle_id=f"cred_hnd_{secrets.token_urlsafe(18)}",
            session_id=session_id,
            task_id=task_id,
            project=project,
            resource_id=resource_id,
            scope=scope,
            allowed_operations=allowed_operations,
            value_visible=False,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl_seconds)).isoformat(),
            revoked=False,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO opaque_handles (
                    handle_id, session_id, task_id, project, resource_id, scope,
                    allowed_operations_json, created_at, expires_at, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    handle.handle_id,
                    handle.session_id,
                    handle.task_id,
                    handle.project,
                    handle.resource_id,
                    handle.scope,
                    json.dumps(handle.allowed_operations),
                    handle.created_at,
                    handle.expires_at,
                ),
            )
        return handle

    def validate_opaque_handle(
        self, handle_id: str, session_id: str, operation: str
    ) -> OpaqueHandle | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM opaque_handles WHERE handle_id = ?", (handle_id,)
            ).fetchone()
        if row is None:
            return None
        handle = OpaqueHandle(
            handle_id=row["handle_id"],
            session_id=row["session_id"],
            task_id=row["task_id"],
            project=row["project"],
            resource_id=row["resource_id"],
            scope=row["scope"],
            allowed_operations=json.loads(row["allowed_operations_json"]),
            value_visible=False,
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            revoked=bool(row["revoked"]),
        )
        if handle.revoked or handle.session_id != session_id:
            return None
        exp = _parse_iso(handle.expires_at)
        if exp is not None and exp <= utc_now():
            return None
        if operation not in handle.allowed_operations:
            return None
        return handle

    def revoke_session_handles(self, session_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE opaque_handles SET revoked = 1 WHERE session_id = ? AND revoked = 0",
                (session_id,),
            )
            return cur.rowcount

    # ------------------------------------------------------------------
    # Audit Events (Section 32)
    # ------------------------------------------------------------------

    def record_audit(self, event: AuditEvent) -> AuditEvent:
        safe_details = scrub_audit_details(event.details)
        clean_event = event.model_copy(update={"details": safe_details})
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_events (
                    event_id, timestamp, event_type, session_id, task_id, project,
                    agent, tool_name, operation, resource_category, resource_id,
                    resource_class, sensitivity, intent_relevance, classifier_model,
                    classifier_version, policy_version, decision, reason_code,
                    matched_rule_id, grant_id, approval_id, disclosure_applied,
                    redacted_fields, classifier_latency_ms, total_latency_ms,
                    cache_hit, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_event.event_id,
                    clean_event.timestamp,
                    clean_event.event_type,
                    clean_event.session_id,
                    clean_event.task_id,
                    clean_event.project,
                    clean_event.agent,
                    clean_event.tool_name,
                    clean_event.operation,
                    clean_event.resource_category,
                    clean_event.resource_id,
                    clean_event.resource_class,
                    clean_event.sensitivity,
                    clean_event.intent_relevance,
                    clean_event.classifier_model,
                    clean_event.classifier_version,
                    clean_event.policy_version,
                    clean_event.decision,
                    clean_event.reason_code,
                    clean_event.matched_rule_id,
                    clean_event.grant_id,
                    clean_event.approval_id,
                    clean_event.disclosure_applied,
                    clean_event.redacted_fields,
                    clean_event.classifier_latency_ms,
                    clean_event.total_latency_ms,
                    1 if clean_event.cache_hit else 0,
                    json.dumps(clean_event.details),
                ),
            )
        return clean_event

    def query_audit(
        self,
        *,
        session_id: str | None = None,
        resource: str | None = None,
        decision: str | None = None,
        since: str | None = None,
        limit: int = 200,
    ) -> list[AuditEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if resource:
            clauses.append("(resource_id LIKE ? OR resource_class LIKE ?)")
            params.extend([f"%{resource}%", f"%{resource}%"])
        if decision:
            clauses.append("decision = ?")
            params.append(decision)
        if since:
            clauses.append("timestamp >= ?")
            params.append(since)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM audit_events {where} ORDER BY timestamp DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_audit(r) for r in rows]

    def export_audit_jsonl(self, session_id: str | None = None) -> str:
        events = list(reversed(self.query_audit(session_id=session_id, limit=10000)))
        return "\n".join(e.model_dump_json() for e in events)

    def audit_metrics(self, session_id: str | None = None) -> dict[str, Any]:
        events = self.query_audit(session_id=session_id, limit=10000)
        by_decision: dict[str, int] = {}
        redacted_total = 0
        latencies: list[float] = []
        clf_latencies: list[float] = []
        cache_hits = 0
        for e in events:
            by_decision[e.decision] = by_decision.get(e.decision, 0) + 1
            redacted_total += e.redacted_fields
            latencies.append(e.total_latency_ms)
            if e.classifier_latency_ms > 0:
                clf_latencies.append(e.classifier_latency_ms)
            if e.cache_hit:
                cache_hits += 1
        return {
            "total_events": len(events),
            "by_decision": by_decision,
            "blocked_operations": by_decision.get("DENY", 0),
            "pending_or_asked": by_decision.get("REQUIRES_APPROVAL", 0),
            "redacted_fields_total": redacted_total,
            "cache_hits": cache_hits,
            "avg_total_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            "avg_classifier_latency_ms": (
                round(sum(clf_latencies) / len(clf_latencies), 2) if clf_latencies else 0.0
            ),
        }

    def purge_history(self, session_id: str | None = None) -> dict[str, int]:
        """Controlled local deletion of audit events / history (Section 28)."""
        with self._lock:
            if session_id:
                c1 = self._conn.execute("DELETE FROM audit_events WHERE session_id = ?", (session_id,)).rowcount
                c2 = self._conn.execute("DELETE FROM approvals WHERE session_id = ?", (session_id,)).rowcount
                c3 = self._conn.execute("DELETE FROM grants WHERE session_id = ?", (session_id,)).rowcount
                c4 = self._conn.execute("DELETE FROM opaque_handles WHERE session_id = ?", (session_id,)).rowcount
                c5 = self._conn.execute("DELETE FROM tasks WHERE session_id = ?", (session_id,)).rowcount
                c6 = self._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,)).rowcount
            else:
                c1 = self._conn.execute("DELETE FROM audit_events").rowcount
                c2 = self._conn.execute("DELETE FROM approvals").rowcount
                c3 = self._conn.execute("DELETE FROM grants").rowcount
                c4 = self._conn.execute("DELETE FROM opaque_handles").rowcount
                c5 = self._conn.execute("DELETE FROM tasks").rowcount
                c6 = self._conn.execute("DELETE FROM sessions").rowcount
        return {
            "audit_events_deleted": c1,
            "approvals_deleted": c2,
            "grants_deleted": c3,
            "handles_deleted": c4,
            "tasks_deleted": c5,
            "sessions_deleted": c6,
        }

    @staticmethod
    def _row_to_audit(row: sqlite3.Row) -> AuditEvent:
        return AuditEvent(
            event_id=row["event_id"],
            timestamp=row["timestamp"],
            event_type=row["event_type"],
            session_id=row["session_id"],
            task_id=row["task_id"],
            project=row["project"],
            agent=row["agent"],
            tool_name=row["tool_name"],
            operation=row["operation"],
            resource_category=row["resource_category"],
            resource_id=row["resource_id"],
            resource_class=row["resource_class"],
            sensitivity=row["sensitivity"],
            intent_relevance=row["intent_relevance"],
            classifier_model=row["classifier_model"],
            classifier_version=row["classifier_version"],
            policy_version=row["policy_version"],
            decision=row["decision"],
            reason_code=row["reason_code"],
            matched_rule_id=row["matched_rule_id"],
            grant_id=row["grant_id"],
            approval_id=row["approval_id"],
            disclosure_applied=row["disclosure_applied"],
            redacted_fields=int(row["redacted_fields"]),
            classifier_latency_ms=float(row["classifier_latency_ms"]),
            total_latency_ms=float(row["total_latency_ms"]),
            cache_hit=bool(row["cache_hit"]),
            details=json.loads(row["details_json"]),
        )
