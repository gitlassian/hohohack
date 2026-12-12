"""Official SafeShip MCP Server (using official `mcp` Python SDK).

Acts as the primary execution & disclosure security boundary when Claude Code
is launched with `--tools "" --strict-mcp-config --mcp-config ...`, AND also
serves as the `kind: "host"` MCP plugin for `Lee-xeo/Claude-Cage`.

NOTE: Tool names, titles, descriptions, and schemas intentionally omit
`Lee-xeo/Claude-Cage`'s `hostbridge.CheckWording()` reserved strings so the
server passes plugin validation verbatim.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
import mcp.types as types
from mcp.server import NotificationOptions, Server
from mcp.server.stdio import stdio_server


def _gateway_config() -> tuple[str, str, str]:
    base_url = os.environ.get("SAFESHIP_GATEWAY_URL", "http://127.0.0.1:8765").rstrip("/")
    session_id = os.environ.get("SAFESHIP_SESSION_ID", "")
    agent_token = os.environ.get("SAFESHIP_AGENT_TOKEN", "")
    return base_url, session_id, agent_token


TOOL_DEFINITIONS: list[types.Tool] = [
    types.Tool(
        name="list_project_files",
        description="List non-restricted source and test files inside the active project workspace.",
        inputSchema={
            "type": "object",
            "properties": {
                "subdir": {"type": "string", "description": "Optional relative subdirectory inside the project."}
            },
        },
    ),
    types.Tool(
        name="read_project_file",
        description="Read a file in the active project subject to deterministic policy and output filtering.",
        inputSchema={
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "description": "Relative file path inside the project."},
                "purpose": {"type": "string", "description": "Short reason why this file is needed."},
            },
        },
    ),
    types.Tool(
        name="search_project",
        description="Search non-restricted source files in the active project.",
        inputSchema={
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive literal search query."}
            },
        },
    ),
    types.Tool(
        name="write_project_file",
        description="Write updated content to an authorized source or documentation file inside the active project.",
        inputSchema={
            "type": "object",
            "required": ["path", "content"],
            "properties": {
                "path": {"type": "string", "description": "Relative path of file to write."},
                "content": {"type": "string", "description": "Full updated text content."},
                "purpose": {"type": "string", "description": "Why this edit matches the current task."},
            },
        },
    ),
    types.Tool(
        name="run_project_tests",
        description="Run unit tests inside the isolated project execution environment.",
        inputSchema={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Relative test path (default: tests)."}
            },
        },
    ),
    types.Tool(
        name="get_service_status",
        description="Return non-sensitive operational status metrics for a project service.",
        inputSchema={
            "type": "object",
            "properties": {
                "service": {"type": "string", "description": "Service name (e.g., payments, authentication, orders)."}
            },
        },
    ),
    types.Tool(
        name="read_service_logs",
        description="Read application service logs with deterministic redaction of sensitive values and personal data.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative log path (default: demo-logs/payments-prod.log)."},
                "purpose": {"type": "string", "description": "Diagnostic purpose."},
            },
        },
    ),
    types.Tool(
        name="inspect_configuration",
        description="Inspect configuration validity and required variable presence without disclosing secret values.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative configuration file path."},
                "purpose": {"type": "string", "description": "Diagnostic purpose."},
            },
        },
    ),
    types.Tool(
        name="check_secret_status",
        description="Check whether a named credential exists using an opaque handle without revealing its raw value.",
        inputSchema={
            "type": "object",
            "properties": {
                "secret_name": {"type": "string", "description": "Environment variable or credential identifier."},
                "path": {"type": "string", "description": "Logical credential resource path."},
                "purpose": {"type": "string", "description": "Diagnostic purpose."},
            },
        },
    ),
    types.Tool(
        name="get_aggregated_metrics",
        description="Query anonymized aggregated transaction statistics without exposing individual customer records.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Dataset resource path."},
                "window_minutes": {"type": "integer", "description": "Optional lookback window in minutes."},
                "purpose": {"type": "string", "description": "Analytical purpose."},
            },
        },
    ),
    types.Tool(
        name="read_restricted_resource",
        description="Request policy-mediated access to a restricted dataset (triggers human approval if missing permission).",
        inputSchema={
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "description": "Resource path or identifier."},
                "purpose": {"type": "string", "description": "Why access is requested for the current task."},
            },
        },
    ),
    types.Tool(
        name="request_capability",
        description="Request an additional scoped capability for the active task.",
        inputSchema={
            "type": "object",
            "required": ["capability", "target", "purpose"],
            "properties": {
                "capability": {"type": "string"},
                "target": {"type": "string"},
                "purpose": {"type": "string"},
            },
        },
    ),
    types.Tool(
        name="get_current_permissions",
        description="Inspect currently authorized capabilities and active scoped grants for this session.",
        inputSchema={"type": "object", "properties": {}},
    ),
]


def create_mcp_server() -> Server:
    async def handle_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=TOOL_DEFINITIONS)

    async def handle_call_tool(
        _ctx: Any, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        name = params.name
        base_url, session_id, agent_token = _gateway_config()
        args = dict(params.arguments or {})

        if not session_id:
            return types.CallToolResult(
                content=[
                    types.TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "decision": "DENY",
                                "reason_code": "INVALID_REQUEST",
                                "message": "SAFESHIP_SESSION_ID is not configured; failing closed.",
                            },
                            indent=2,
                        ),
                    )
                ]
            )

        headers: dict[str, str] = {}
        if agent_token:
            headers["X-SafeShip-Agent-Token"] = agent_token

        payload = {
            "session_id": session_id,
            "tool_name": name,
            "arguments": args,
            "purpose": str(args.get("purpose", "")),
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{base_url}/api/v1/tools/invoke",
                    json=payload,
                    headers=headers,
                )
                if resp.status_code != 200:
                    return types.CallToolResult(
                        content=[
                            types.TextContent(
                                type="text",
                                text=json.dumps(
                                    {
                                        "decision": "DENY",
                                        "reason_code": "CLASSIFIER_UNAVAILABLE",
                                        "status_code": resp.status_code,
                                        "message": "SafeShip Gateway rejected or failed request; failing closed.",
                                    },
                                    indent=2,
                                ),
                            )
                        ]
                    )
                data = resp.json()
                return types.CallToolResult(
                    content=[
                        types.TextContent(
                            type="text",
                            text=json.dumps(data, indent=2, ensure_ascii=False),
                        )
                    ]
                )
        except Exception as exc:
            # Section 3.5 Fail-Closed: Gateway unavailable -> NEVER allow!
            return types.CallToolResult(
                content=[
                    types.TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "decision": "DENY",
                                "reason_code": "CLASSIFIER_UNAVAILABLE",
                                "message": f"SafeShip Gateway unreachable ({type(exc).__name__}); failing closed.",
                            },
                            indent=2,
                        ),
                    )
                ]
            )

    return Server(
        "safeship",
        version="0.1.0",
        on_list_tools=handle_list_tools,
        on_call_tool=handle_call_tool,
    )


async def _run_stdio() -> None:
    server = create_mcp_server()
    init_opts = server.create_initialization_options(
        notification_options=NotificationOptions(tools_changed=True)
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, init_opts)


def main() -> None:
    # Ensure safeship root is importable
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    asyncio.run(_run_stdio())


if __name__ == "__main__":
    main()
