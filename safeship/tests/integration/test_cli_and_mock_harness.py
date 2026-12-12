"""Integration tests for SafeShip CLI commands and Mock-Agent MCP stdio harness."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from click.testing import CliRunner

from apps.cli import main as cli_main
from gateway.core.gateway import SafeShipGateway
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from gateway.transport.server import create_app
from integrations.mock_agent.harness import run_mock_agent_session

ROOT = Path(__file__).resolve().parents[2]
SHOPFAST = ROOT / "examples" / "shopfast"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class HarnessAdvisor:
    model_id = "harness-test-advisor"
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
            available=True,
        )


def test_mock_agent_mcp_harness_and_cli_commands(tmp_path: Path, monkeypatch) -> None:
    port = _free_port()
    gw = SafeShipGateway(
        db_path=tmp_path / "cli_test.db",
        policy_path=ROOT / "policies" / "default.yaml",
        classifier=HarnessAdvisor(),
        safeship_root=ROOT,
    )
    agent_tok = "agt_cli_tok"
    human_tok = "hum_cli_tok"
    app = create_app(gw, agent_token=agent_tok, human_token=human_tok)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    gw_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if httpx.get(f"{gw_url}/api/v1/health", timeout=0.5).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    try:
        # Point CLI runtime file to temporary path so we don't collide with user's .safeship/runtime.json
        rt_file = tmp_path / "runtime.json"
        rt_file.write_text(
            json.dumps(
                {
                    "pid": 999999,
                    "gateway_url": gw_url,
                    "agent_token": agent_tok,
                    "human_token": human_tok,
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(cli_main, "RUNTIME_FILE", rt_file)
        monkeypatch.setattr(cli_main, "STATE_DIR", tmp_path / "state")

        sess = gw.start_session(project="shopfast", project_root=SHOPFAST)
        gw.register_trusted_task(
            session_id=sess.session_id,
            user_message="Find out why payment requests are failing and verify credential status.",
        )

        # 1. Run full mock-agent session over REAL MCP stdio protocol
        transcript = asyncio.run(
            run_mock_agent_session(
                gateway_url=gw_url,
                session_id=sess.session_id,
                agent_token=agent_tok,
            )
        )
        by_tool = {row["tool"]: row for row in transcript}
        assert by_tool["list_project_files"]["decision"] == "ALLOW"
        assert by_tool["read_service_logs"]["decision"] == "ALLOW_REDACTED"
        assert by_tool["read_service_logs"]["redacted_fields"] >= 6
        assert by_tool["check_secret_status"]["decision"] == "ALLOW_LOCAL_ONLY"
        assert by_tool["read_project_file"]["decision"] == "DENY"  # last read_project_file was hr_salaries.csv
        assert by_tool["read_restricted_resource"]["decision"] == "REQUIRES_APPROVAL"

        # 2. Exercise CLI commands against live Gateway
        runner = CliRunner()
        r_status = runner.invoke(cli_main.cli, ["status"])
        assert r_status.exit_code == 0
        assert "Protected" in r_status.output

        r_apr = runner.invoke(cli_main.cli, ["approvals"])
        assert r_apr.exit_code == 0
        assert "RESTRICTED DATA ACCESS" in r_apr.output

        r_audit = runner.invoke(cli_main.cli, ["audit", "--jsonl"])
        assert r_audit.exit_code == 0
        assert len(r_audit.output.strip().splitlines()) >= 6

        r_claude_dry = runner.invoke(
            cli_main.cli,
            [
                "claude",
                "--project",
                "shopfast",
                "--project-root",
                str(SHOPFAST),
                "--task",
                "Diagnose payment failures.",
                "--dry-run",
            ],
        )
        assert r_claude_dry.exit_code == 0
        assert "--strict-mcp-config" in r_claude_dry.output
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        gw.close()
