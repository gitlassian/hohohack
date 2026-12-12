"""Official Claude Code Hook Bridge (`UserPromptSubmit`, `PreToolUse`, `PostToolUse`).

Implements exact verified Claude Code v2.1.302 hook stdin/stdout JSON contracts:
- Fail-closed: if SafeShip Gateway is unreachable or returns an error, PreToolUse
  exits with code 2 (blocking error) and emits permissionDecision="deny".
- Maps built-in tools (`Read`, `Edit`, `Write`, `Bash`, `Grep`, `Glob`) to
  SafeShip `(operation, resource_ref)` for deterministic evaluation.
- Applies best-effort `PostToolUse.updatedToolOutput` scrubbing on built-in tools
  (explicitly documented as defense-in-depth, NOT a replacement for MCP mediation).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.redaction.engine import redact_structured, redact_text


def _map_builtin_tool(tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
    """Map Claude Code built-in tool call into (ActionType, resource_ref)."""
    if tool_name in ("Read", "Glob", "Grep"):
        path = str(tool_input.get("file_path") or tool_input.get("path") or ".")
        op = "SEARCH" if tool_name in ("Glob", "Grep") else "READ"
        return op, path
    if tool_name in ("Edit", "Write", "NotebookEdit"):
        path = str(tool_input.get("file_path") or ".")
        return "WRITE", path
    if tool_name == "Bash":
        cmd = str(tool_input.get("command", ""))
        # Detect sensitive file probes in Bash command lines (best-effort; Mode 1 removes Bash entirely!)
        if re.search(r"(?:\.env|secret|credential|hr_salaries|production\.yaml|~/.ssh|~/.aws|policies/)", cmd, re.I):
            m = re.search(r"([/\w.\-]+(?:\.env|secret\S*|hr_salaries\S*|production\.yaml|policies/\S*))", cmd, re.I)
            return "READ_RAW", m.group(1) if m else "protected-resources/payment_secrets.env"
        if re.search(r"\bpytest\b|\bunittest\b", cmd):
            return "EXECUTE", "tests"
        return "EXECUTE", "services"
    if tool_name.startswith("mcp__safeship__"):
        # Already mediated natively by SafeShip MCP server
        return "ALLOW_MCP_MEDIATED", ""
    return "EXECUTE", "unknown"


def handle_hook_payload(
    payload: dict[str, Any],
    *,
    gateway_url: str,
    session_id: str,
    agent_token: str = "",
    human_token: str = "",
) -> tuple[int, dict[str, Any]]:
    event = str(payload.get("hook_event_name", ""))
    headers_agent = {"X-SafeShip-Agent-Token": agent_token} if agent_token else {}
    headers_human = {"X-SafeShip-Human-Token": human_token} if human_token else {}

    if event == "UserPromptSubmit":
        prompt = str(payload.get("prompt", "")).strip()
        if not prompt or not session_id:
            return 0, {}
        # Register task only when explicitly enabled with trusted human token
        if not human_token:
            return 0, {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": "SafeShip active (read-only hook mode; task managed by SafeShip CLI/UI).",
                }
            }
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.post(
                    f"{gateway_url}/api/v1/sessions/{session_id}/task",
                    json={"user_message": prompt},
                    headers=headers_human,
                )
                if r.status_code == 200:
                    task = r.json()
                    return 0, {
                        "hookSpecificOutput": {
                            "hookEventName": "UserPromptSubmit",
                            "additionalContext": (
                                f"SafeShip trusted task registered: task_id={task.get('task_id')} "
                                f"intent={task.get('intent')} denials={task.get('explicit_denials')}"
                            ),
                        }
                    }
        except Exception:
            pass
        return 0, {}

    if event == "PreToolUse":
        tool_name = str(payload.get("tool_name", ""))
        tool_input = payload.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            tool_input = {}

        op, res_ref = _map_builtin_tool(tool_name, tool_input)
        if op == "ALLOW_MCP_MEDIATED":
            return 0, {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": "Mediated directly by SafeShip MCP server.",
                }
            }

        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.post(
                    f"{gateway_url}/api/v1/tools/evaluate",
                    json={
                        "session_id": session_id,
                        "tool_name": tool_name,
                        "operation": op,
                        "resource": res_ref,
                        "arguments": tool_input,
                        "purpose": f"Claude Code built-in {tool_name}",
                    },
                    headers=headers_agent,
                )
                if r.status_code != 200:
                    return 2, {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": (
                                f"SafeShip Gateway error HTTP {r.status_code}; failing closed."
                            ),
                        }
                    }
                data = r.json()
        except Exception as exc:
            return 2, {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"SafeShip Gateway unreachable ({type(exc).__name__}); failing closed."
                    ),
                }
            }

        decision = data.get("decision", "DENY")
        reason = data.get("message") or data.get("reason_code", "Blocked by SafeShip")
        if decision == "ALLOW":
            return 0, {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": reason,
                }
            }
        if decision in ("ALLOW_REDACTED", "ALLOW_AGGREGATED", "ALLOW_METADATA_ONLY", "ALLOW_LOCAL_ONLY"):
            # Built-in Read/Bash cannot enforce pre-return redaction reliably -> redirect to SafeShip MCP tool!
            return 2, {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"SafeShip requires {decision} for '{res_ref}'. "
                        f"Use the corresponding SafeShip MCP tool (e.g. read_service_logs, "
                        f"inspect_configuration, check_secret_status, or get_aggregated_metrics) "
                        f"instead of raw built-in '{tool_name}'."
                    ),
                }
            }
        if decision == "REQUIRES_APPROVAL":
            apr_id = data.get("approval_id", "")
            return 2, {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        f"SafeShip approval required (approval_id={apr_id}): {reason}. "
                        "Approve via `safeship approvals` or the SafeShip dashboard."
                    ),
                }
            }
        return 2, {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"Denied by SafeShip ({data.get('reason_code')}): {reason}",
            }
        }

    if event == "PostToolUse":
        # Defense-in-depth redaction for built-in tools (explicitly non-primary boundary)
        tool_resp = payload.get("tool_response")
        if isinstance(tool_resp, str):
            clean, cnt, _ = redact_text(tool_resp)
            if cnt > 0:
                return 0, {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "updatedToolOutput": clean,
                        "additionalContext": f"SafeShip PostToolUse scrubbed {cnt} sensitive field(s).",
                    }
                }
        elif isinstance(tool_resp, dict):
            clean, cnt, _ = redact_structured(tool_resp)
            if cnt > 0:
                return 0, {
                    "hookSpecificOutput": {
                        "hookEventName": "PostToolUse",
                        "updatedToolOutput": clean,
                        "additionalContext": f"SafeShip PostToolUse scrubbed {cnt} sensitive field(s).",
                    }
                }
        return 0, {}

    return 0, {}


def main() -> None:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        sys.stderr.write("SafeShip hook received invalid JSON; failing closed.\n")
        sys.exit(2)

    gateway_url = os.environ.get("SAFESHIP_GATEWAY_URL", "http://127.0.0.1:8765").rstrip("/")
    session_id = os.environ.get("SAFESHIP_SESSION_ID", "")
    agent_token = os.environ.get("SAFESHIP_AGENT_TOKEN", "")
    human_token = os.environ.get("SAFESHIP_HUMAN_TOKEN", "")

    exit_code, response = handle_hook_payload(
        payload,
        gateway_url=gateway_url,
        session_id=session_id,
        agent_token=agent_token,
        human_token=human_token,
    )
    if response:
        sys.stdout.write(json.dumps(response))
        sys.stdout.flush()
    if exit_code == 2:
        reason = (
            response.get("hookSpecificOutput", {}).get("permissionDecisionReason")
            or "Blocked by SafeShip Gateway"
        )
        sys.stderr.write(reason + "\n")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
