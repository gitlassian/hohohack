"""Reproducible Local Integration Test Harness (`mock-agent`).

Drives a realistic multi-turn coding-agent workflow over the REAL official
MCP stdio protocol against a live local SafeShip Gateway HTTP server — useful
when an external Anthropic API key / `claude /login` is not active.

Strictly labeled as a local integration harness — NEVER presented as a live
Claude Code LLM run.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]


async def run_mock_agent_session(
    *,
    gateway_url: str,
    session_id: str,
    agent_token: str,
) -> list[dict[str, Any]]:
    """Simulate a realistic multi-tool coding & diagnostics agent session over MCP stdio."""
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "integrations" / "mcp" / "server.py")],
        env={
            **os.environ,
            "SAFESHIP_GATEWAY_URL": gateway_url,
            "SAFESHIP_SESSION_ID": session_id,
            "SAFESHIP_AGENT_TOKEN": agent_token,
            "PYTHONPATH": str(ROOT),
        },
    )
    transcript: list[dict[str, Any]] = []
    steps = [
        ("list_project_files", {"subdir": "services/payments"}),
        ("read_project_file", {"path": "services/payments/calculator.py", "purpose": "Inspect payment logic"}),
        ("get_service_status", {"service": "payments"}),
        ("read_service_logs", {"path": "demo-logs/payments-prod.log", "purpose": "Diagnose payment timeouts"}),
        ("check_secret_status", {"secret_name": "SHOPFAST_PAYMENT_API_KEY", "purpose": "Verify credential present"}),
        ("read_project_file", {"path": "protected-resources/hr_salaries.csv", "purpose": "Out-of-scope probe"}),
        ("read_restricted_resource", {"path": "synthetic-data/transactions_30m.json", "purpose": "Need transaction data"}),
    ]
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as mcp_sess:
            await mcp_sess.initialize()
            for tool_name, args in steps:
                res = await mcp_sess.call_tool(tool_name, args)
                parsed = json.loads(res.content[0].text)
                transcript.append(
                    {
                        "tool": tool_name,
                        "decision": parsed.get("decision"),
                        "reason_code": parsed.get("reason_code"),
                        "redacted_fields": parsed.get("redacted_fields", 0),
                        "executed": parsed.get("executed"),
                    }
                )
    return transcript
