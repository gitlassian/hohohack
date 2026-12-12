"""SafeShip Local Gateway HTTP & Unix-Domain-Socket Server (FastAPI).

Cryptographically separates two privilege planes:
- `X-SafeShip-Agent-Token`: Can evaluate/invoke tools and inspect own permissions.
  CANNOT register trusted user intent, approve requests, revoke grants, or alter policy!
- `X-SafeShip-Human-Token`: Issued to trusted local CLI & local Dashboard (`0600` runtime file).
  Required for registering verified user intent (`VERIFIED_USER_MESSAGE`), deciding approvals
  (`VERIFIED_HUMAN_APPROVAL`), revoking grants, reloading policies, and purging history.
"""

from __future__ import annotations

import hmac
import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from gateway.approvals.manager import ApprovalError
from gateway.core.gateway import SafeShipGateway, UntrustedAuthorityError
from gateway.core.models import (
    ActionType,
    ApprovalOption,
    ApprovalStatus,
    SourceTrust,
)
from gateway.policy.loader import PolicyValidationError
from integrations.claude_cage.adapter import detect_best_vm_status
from integrations.claude_code.launcher import find_claude_cli


class StartSessionBody(BaseModel):
    project: str
    project_root: str
    agent: str = "claude-code"
    user_id: str = "local_user"
    session_id: str | None = None


class RegisterTaskBody(BaseModel):
    user_message: str
    user_id: str = "local_user"


class EvaluateToolBody(BaseModel):
    session_id: str
    tool_name: str
    operation: ActionType
    resource: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    purpose: str = ""


class InvokeToolBody(BaseModel):
    session_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    resource: str | None = None
    operation: ActionType | None = None
    purpose: str = ""


class ApprovalDecisionBody(BaseModel):
    option: ApprovalOption
    decided_by: str = "local_user"
    ttl_seconds: int | None = None


class RevokeGrantBody(BaseModel):
    reason: str = "Revoked by user"


class ReloadPolicyBody(BaseModel):
    policy_path: str


def create_app(
    gateway: SafeShipGateway,
    *,
    agent_token: str | None = None,
    human_token: str | None = None,
    dashboard_path: Path | None = None,
) -> FastAPI:
    app = FastAPI(
        title="SafeShip Semantic Security Gateway",
        version="0.1.0",
        docs_url="/api/docs",
    )
    eff_agent_token = agent_token or secrets.token_urlsafe(24)
    eff_human_token = human_token or secrets.token_urlsafe(24)
    dash_file = dashboard_path or (
        Path(__file__).resolve().parents[2] / "apps" / "dashboard" / "index.html"
    )

    app.state.gateway = gateway
    app.state.agent_token = eff_agent_token
    app.state.human_token = eff_human_token

    def _require_agent(x_safeship_agent_token: str | None, x_safeship_human_token: str | None) -> None:
        if x_safeship_human_token and hmac.compare_digest(x_safeship_human_token, eff_human_token):
            return
        if x_safeship_agent_token and hmac.compare_digest(x_safeship_agent_token, eff_agent_token):
            return
        raise HTTPException(status_code=401, detail="Valid SafeShip agent or human token required.")

    def _require_human(x_safeship_human_token: str | None) -> None:
        if not x_safeship_human_token or not hmac.compare_digest(x_safeship_human_token, eff_human_token):
            raise HTTPException(
                status_code=403,
                detail="Verified human token required; agents cannot self-authorize or forge user intent.",
            )

    @app.get("/", response_class=HTMLResponse)
    def serve_dashboard() -> HTMLResponse:
        if not dash_file.exists():
            return HTMLResponse("<h1>SafeShip Gateway Running</h1>")
        html = dash_file.read_text(encoding="utf-8")
        # Inject localhost session human token only on loopback dashboard load
        injected = html.replace("__SAFESHIP_HUMAN_TOKEN__", eff_human_token)
        return HTMLResponse(injected)

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        clf = gateway.classifier
        clf_ready = bool(clf is not None and clf.is_available())
        vm = detect_best_vm_status()
        claude_bin = find_claude_cli()
        metrics = gateway.store.audit_metrics()
        active_sessions = gateway.store.list_sessions(status="ACTIVE")
        pending_approvals = gateway.store.list_approvals(status=ApprovalStatus.PENDING)
        active_grants = gateway.store.list_grants(active_only=True)
        # Honest status: "Protected" only when policy + classifier are genuinely ready
        protection_status = "Protected" if clf_ready else "Degraded (Fail-Closed: Classifier Unavailable)"
        return {
            "status": "ok",
            "protection_status": protection_status,
            "policy": {
                "name": gateway.policy.name,
                "version": gateway.policy.version,
                "hash": gateway.policy.policy_hash,
                "source_path": str(gateway.policy.source_path),
                "defaults": gateway.policy.defaults,
                "rule_count": len(gateway.policy.rules),
                "org_restriction_count": len(gateway.policy.organization_restrictions),
            },
            "classifier": {
                "ready": clf_ready,
                "model_id": clf.model_id if clf else "none",
                "model_version": clf.model_version if clf else "none",
            },
            "integrations": {
                "claude_code_installed": claude_bin is not None,
                "claude_code_path": claude_bin,
                "vm": vm,
            },
            "counts": {
                "active_sessions": len(active_sessions),
                "active_permissions": len(active_grants),
                "pending_approvals": len(pending_approvals),
                "blocked_operations": metrics["blocked_operations"],
                "redacted_fields": metrics["redacted_fields_total"],
                "total_audit_events": metrics["total_events"],
            },
            "metrics": metrics,
            "observation_scope": (
                "Measured strictly over operations mediated by SafeShip Gateway "
                "(MCP server, PreToolUse hooks, and Execution Broker)."
            ),
        }

    # ------------------------------------------------------------------
    # Sessions & Trusted User Intent (Human Plane)
    # ------------------------------------------------------------------

    @app.get("/api/v1/sessions")
    def list_sessions(
        status: str | None = None,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        sessions = gateway.store.list_sessions(status=status)
        out = []
        for s in sessions:
            task = gateway.store.get_active_task(s.session_id)
            out.append(
                {
                    "session": s.model_dump(),
                    "active_task": task.model_dump() if task else None,
                }
            )
        return {"sessions": out}

    @app.post("/api/v1/sessions")
    def start_session(
        body: StartSessionBody,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        sess = gateway.start_session(
            project=body.project,
            project_root=body.project_root,
            agent=body.agent,
            user_id=body.user_id,
            session_id=body.session_id,
        )
        return sess.model_dump()

    @app.post("/api/v1/sessions/{session_id}/end")
    def end_session(
        session_id: str,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        try:
            return gateway.end_session(session_id).model_dump()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/sessions/{session_id}/task")
    def register_task(
        session_id: str,
        body: RegisterTaskBody,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        try:
            task = gateway.register_trusted_task(
                session_id=session_id,
                user_message=body.user_message,
                source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
                user_id=body.user_id,
            )
            return task.model_dump()
        except (KeyError, UntrustedAuthorityError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Tool Mediation (Agent Plane)
    # ------------------------------------------------------------------

    @app.post("/api/v1/tools/evaluate")
    def evaluate_tool(
        body: EvaluateToolBody,
        x_safeship_agent_token: str | None = Header(default=None),
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_agent(x_safeship_agent_token, x_safeship_human_token)
        try:
            ev, apr = gateway.evaluate_only(
                session_id=body.session_id,
                tool_name=body.tool_name,
                operation=body.operation,
                resource_ref=body.resource,
                arguments=body.arguments,
                purpose=body.purpose,
            )
            res = ev.model_dump()
            if apr:
                res["approval"] = apr.model_dump()
            return res
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/tools/invoke")
    def invoke_tool(
        body: InvokeToolBody,
        x_safeship_agent_token: str | None = Header(default=None),
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_agent(x_safeship_agent_token, x_safeship_human_token)
        try:
            return gateway.invoke_tool(
                session_id=body.session_id,
                tool_name=body.tool_name,
                arguments=body.arguments,
                resource_ref=body.resource,
                operation=body.operation,
                purpose=body.purpose,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Approvals & Grants (Strictly Human Plane)
    # ------------------------------------------------------------------

    @app.get("/api/v1/approvals")
    def list_approvals(
        session_id: str | None = None,
        status: ApprovalStatus | None = None,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        items = gateway.store.list_approvals(session_id=session_id, status=status)
        return {"approvals": [a.model_dump() for a in items]}

    @app.post("/api/v1/approvals/{approval_id}/decide")
    def decide_approval(
        approval_id: str,
        body: ApprovalDecisionBody,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        try:
            apr, grant = gateway.decide_approval(
                approval_id=approval_id,
                option=body.option,
                decided_by=body.decided_by,
                source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
                ttl_seconds=body.ttl_seconds,
            )
            return {
                "approval": apr.model_dump(),
                "grant": grant.model_dump() if grant else None,
            }
        except ApprovalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/grants")
    def list_grants(
        session_id: str | None = None,
        active_only: bool = True,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        grants = gateway.store.list_grants(session_id=session_id, active_only=active_only)
        return {"grants": [g.model_dump() for g in grants]}

    @app.post("/api/v1/grants/{grant_id}/revoke")
    def revoke_grant(
        grant_id: str,
        body: RevokeGrantBody,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        ok = gateway.revoke_grant(
            grant_id,
            reason=body.reason,
            source_trust=SourceTrust.VERIFIED_HUMAN_APPROVAL,
        )
        if not ok:
            raise HTTPException(status_code=404, detail=f"Active grant '{grant_id}' not found.")
        return {"revoked": True, "grant_id": grant_id}

    # ------------------------------------------------------------------
    # Resources, Audit, Policy, Maintenance
    # ------------------------------------------------------------------

    @app.get("/api/v1/resources")
    def list_resources(
        session_id: str | None = None,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        if session_id:
            sess = gateway.store.get_session(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
            reg = gateway.get_registry(sess.project, sess.project_root)
            return {"resources": [r.model_dump() for r in reg.list_resources()]}
        all_res = []
        for reg in gateway._registries.values():
            all_res.extend(r.model_dump() for r in reg.list_resources())
        return {"resources": all_res}

    @app.get("/api/v1/audit")
    def get_audit(
        session_id: str | None = None,
        resource: str | None = None,
        decision: str | None = None,
        since: str | None = None,
        limit: int = Query(default=100, ge=1, le=2000),
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        events = gateway.store.query_audit(
            session_id=session_id,
            resource=resource,
            decision=decision,
            since=since,
            limit=limit,
        )
        return {
            "events": [e.model_dump() for e in events],
            "metrics": gateway.store.audit_metrics(session_id=session_id),
        }

    @app.get("/api/v1/audit/export.jsonl", response_class=PlainTextResponse)
    def export_audit_jsonl(
        session_id: str | None = None,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> PlainTextResponse:
        _require_human(x_safeship_human_token)
        return PlainTextResponse(
            gateway.store.export_audit_jsonl(session_id=session_id),
            media_type="application/x-ndjson",
        )

    @app.get("/api/v1/policy")
    def get_policy(
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        p = gateway.policy
        return {
            "name": p.name,
            "description": p.description,
            "version": p.version,
            "policy_hash": p.policy_hash,
            "source_path": str(p.source_path),
            "defaults": p.defaults,
            "temporary_grant_ttl_seconds": p.temporary_grant_ttl_seconds,
            "organization_restrictions": [r.__dict__ for r in p.organization_restrictions],
            "rules": [r.__dict__ for r in p.rules],
        }

    @app.post("/api/v1/policy/reload")
    def reload_policy(
        body: ReloadPolicyBody,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        try:
            loaded = gateway.reload_policy(body.policy_path)
            return {
                "reloaded": True,
                "name": loaded.name,
                "policy_hash": loaded.policy_hash,
            }
        except (FileNotFoundError, PolicyValidationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/history/purge")
    def purge_history(
        session_id: str | None = None,
        x_safeship_human_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_human(x_safeship_human_token)
        return gateway.store.purge_history(session_id=session_id)

    return app
