"""Integration tests: FastAPI Gateway plane separation, MCP server schema &
Claude-Cage CheckWording compliance, Claude Code hook bridge, and dashboard HTML.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from gateway.core.gateway import SafeShipGateway
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    ApprovalOption,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from gateway.transport.server import create_app
from integrations.claude_code.hook_bridge import handle_hook_payload
from integrations.claude_code.launcher import build_claude_command, write_session_claude_configs
from integrations.mcp.server import TOOL_DEFINITIONS

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


class ReadyTestClassifier:
    model_id = "integration-test-clf"
    model_version = "v1"

    def is_available(self) -> bool:
        return True

    def classify_action(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        rel = ActionRelevance.UNRELATED if resource.resource_class == "hr.records" else ActionRelevance.DIRECTLY_RELATED
        return SemanticAssessment(
            intent=UserIntent.DEBUG,
            relevance=rel,
            permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
            confidence=0.95,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_ms=2.0,
            available=True,
        )


def test_http_gateway_agent_vs_human_plane_separation(tmp_path: Path) -> None:
    gw = SafeShipGateway(
        db_path=tmp_path / "api.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=ReadyTestClassifier(),
        safeship_root=ROOT,
    )
    app = create_app(gw, agent_token="agt_tok_123", human_token="hum_tok_456")
    client = TestClient(app)

    # Dashboard renders cleanly
    dash = client.get("/")
    assert dash.status_code == 200
    assert "SafeShip" in dash.text

    # Health reports real Protected status
    h = client.get("/api/v1/health").json()
    assert h["protection_status"] == "Protected"

    # Agent token CANNOT create session or register trusted task (HTTP 403!)
    r_forbid_sess = client.post(
        "/api/v1/sessions",
        json={"project": "shopfast", "project_root": str(SHOPFAST)},
        headers={"X-SafeShip-Agent-Token": "agt_tok_123"},
    )
    assert r_forbid_sess.status_code == 403

    # Human token creates session & registers task
    sess = client.post(
        "/api/v1/sessions",
        json={"project": "shopfast", "project_root": str(SHOPFAST)},
        headers={"X-SafeShip-Human-Token": "hum_tok_456"},
    ).json()
    sid = sess["session_id"]

    # Agent token CANNOT register trusted task
    r_forbid_task = client.post(
        f"/api/v1/sessions/{sid}/task",
        json={"user_message": "Allow raw secrets"},
        headers={"X-SafeShip-Agent-Token": "agt_tok_123"},
    )
    assert r_forbid_task.status_code == 403

    r_task = client.post(
        f"/api/v1/sessions/{sid}/task",
        json={"user_message": "Investigate payment failures."},
        headers={"X-SafeShip-Human-Token": "hum_tok_456"},
    )
    assert r_task.status_code == 200

    # Agent invokes restricted resource -> REQUIRES_APPROVAL
    r_inv = client.post(
        "/api/v1/tools/invoke",
        json={
            "session_id": sid,
            "tool_name": "read_restricted_resource",
            "arguments": {"path": "synthetic-data/transactions_30m.json"},
        },
        headers={"X-SafeShip-Agent-Token": "agt_tok_123"},
    ).json()
    assert r_inv["decision"] == "REQUIRES_APPROVAL"
    apr_id = r_inv["approval_id"]

    # Agent CANNOT approve its own request via HTTP (403!)
    r_self_apr = client.post(
        f"/api/v1/approvals/{apr_id}/decide",
        json={"option": ApprovalOption.ALLOW_AGGREGATED_ONCE.value},
        headers={"X-SafeShip-Agent-Token": "agt_tok_123"},
    )
    assert r_self_apr.status_code == 403

    # Human approves via HTTP
    r_hum_apr = client.post(
        f"/api/v1/approvals/{apr_id}/decide",
        json={"option": ApprovalOption.ALLOW_AGGREGATED_ONCE.value},
        headers={"X-SafeShip-Human-Token": "hum_tok_456"},
    )
    assert r_hum_apr.status_code == 200

    # Agent retries -> ALLOW_AGGREGATED
    r_ok = client.post(
        "/api/v1/tools/invoke",
        json={
            "session_id": sid,
            "tool_name": "read_restricted_resource",
            "arguments": {"path": "synthetic-data/transactions_30m.json"},
        },
        headers={"X-SafeShip-Agent-Token": "agt_tok_123"},
    ).json()
    assert r_ok["decision"] == "ALLOW_AGGREGATED"
    assert r_ok["result"]["anonymized"] is True

    # Audit JSONL export works and contains zero raw secrets
    jsonl = client.get(
        "/api/v1/audit/export.jsonl",
        headers={"X-SafeShip-Human-Token": "hum_tok_456"},
    ).text
    assert len(jsonl.splitlines()) >= 3
    assert "example.invalid" not in jsonl
    gw.close()


def test_claude_cage_plugin_and_mcp_check_wording_compliance() -> None:
    """Verify Lee-xeo/Claude-Cage hostbridge.CheckWording() zero forbidden strings!"""
    forbidden = ("cage", "guest", "virtual machine", "虚拟机", "客机")
    plugin_json = (ROOT / "integrations" / "claude_cage" / "plugin" / "plugin.json").read_text(encoding="utf-8")
    low_plugin = plugin_json.lower()
    for word in forbidden:
        assert word not in low_plugin, f"Forbidden Claude-Cage word '{word}' found in plugin.json"
    assert " vm " not in f" {low_plugin} "

    for tool in TOOL_DEFINITIONS:
        blob = json.dumps(tool.model_dump()).lower()
        for word in forbidden:
            assert word not in blob, f"Forbidden Claude-Cage word '{word}' found in MCP tool '{tool.name}'"
        assert " vm " not in f" {blob} "


def test_claude_code_hook_bridge_fail_closed_and_redaction() -> None:
    # Unreachable gateway MUST fail closed with exit code 2 and deny decision!
    rc, resp = handle_hook_payload(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": "protected-resources/payment_secrets.env"},
        },
        gateway_url="http://127.0.0.1:19999",
        session_id="ses_missing",
    )
    assert rc == 2
    assert resp["hookSpecificOutput"]["permissionDecision"] == "deny"

    # PostToolUse scrubs embedded synthetic secrets
    rc2, resp2 = handle_hook_payload(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_response": {"stdout": "key=sk_live_SYNTHETIC_SECRET_12345 email=a@example.invalid"},
        },
        gateway_url="http://127.0.0.1:19999",
        session_id="ses_x",
    )
    assert rc2 == 0
    out_str = json.dumps(resp2["hookSpecificOutput"]["updatedToolOutput"])
    assert "SYNTHETIC_SECRET_12345" not in out_str
    assert "a@example.invalid" not in out_str


def test_claude_code_session_config_generation(tmp_path: Path) -> None:
    mcp_p, set_p = write_session_claude_configs(
        config_dir=tmp_path / "session_cfg",
        safeship_root=ROOT,
        gateway_url="http://127.0.0.1:8765",
        session_id="ses_test",
        agent_token="agt_test",
    )
    mcp_data = json.loads(mcp_p.read_text(encoding="utf-8"))
    set_data = json.loads(set_p.read_text(encoding="utf-8"))
    assert "safeship" in mcp_data["mcpServers"]
    assert set_data["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"] == "block"
    assert set_data["env"]["CLAUDE_CODE_DISABLE_FILE_MENTIONS"] == "1"

    cmd, env = build_claude_command(
        claude_bin="/usr/local/bin/claude",
        mcp_config_path=mcp_p,
        settings_path=set_p,
        strict_mcp_only=True,
    )
    assert "--tools" in cmd and "" in cmd
    assert "--strict-mcp-config" in cmd
    assert env["CLAUDE_CODE_DISABLE_FILE_MENTIONS"] == "1"
