"""Per-session Claude Code config generator and stock CLI launcher.

NEVER modifies global `~/.claude/` settings or reads user credentials.
Writes isolated session config files inside `<state_dir>/claude-sessions/<session_id>/`
and builds verified CLI arguments for stock `claude` (tested against v2.1.302).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any


def find_claude_cli() -> str | None:
    return shutil.which("claude")


def write_session_claude_configs(
    *,
    config_dir: Path,
    safeship_root: Path,
    gateway_url: str,
    session_id: str,
    agent_token: str,
    human_token: str = "",
    python_executable: str | None = None,
) -> tuple[Path, Path]:
    """Generate isolated `mcp-config.json` and `claude-settings.json` for a session."""
    config_dir.mkdir(parents=True, exist_ok=True)
    py_exe = python_executable or sys.executable
    mcp_server_script = str((safeship_root / "integrations" / "mcp" / "server.py").resolve())
    hook_script = str((safeship_root / "integrations" / "claude_code" / "hook_bridge.py").resolve())

    mcp_cfg = {
        "mcpServers": {
            "safeship": {
                "type": "stdio",
                "command": py_exe,
                "args": [mcp_server_script],
                "env": {
                    "SAFESHIP_GATEWAY_URL": gateway_url,
                    "SAFESHIP_SESSION_ID": session_id,
                    "SAFESHIP_AGENT_TOKEN": agent_token,
                    "PYTHONPATH": str(safeship_root.resolve()),
                },
            }
        }
    }
    mcp_path = config_dir / "mcp-config.json"
    mcp_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")

    # Official Claude Code v2.1.302 hooks with fail-closed `onFailure: "block"`
    hook_cmd = [py_exe, hook_script]
    settings_cfg: dict[str, Any] = {
        "env": {
            "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
            "SAFESHIP_GATEWAY_URL": gateway_url,
            "SAFESHIP_SESSION_ID": session_id,
            "SAFESHIP_AGENT_TOKEN": agent_token,
            **({"SAFESHIP_HUMAN_TOKEN": human_token} if human_token else {}),
        },
        "permissions": {
            "deny": [
                "Read(.env)",
                "Read(**/*.env)",
                "Read(protected-resources/**)",
                "Edit(protected-resources/**)",
            ]
        },
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "args": hook_cmd,
                            "timeout": 10,
                            "onFailure": "block",
                        }
                    ],
                }
            ],
            "UserPromptSubmit": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "args": hook_cmd,
                            "timeout": 10,
                        }
                    ]
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "args": hook_cmd,
                            "timeout": 10,
                        }
                    ],
                }
            ],
        },
    }
    settings_path = config_dir / "claude-settings.json"
    settings_path.write_text(json.dumps(settings_cfg, indent=2) + "\n", encoding="utf-8")
    return mcp_path, settings_path


def build_claude_command(
    *,
    claude_bin: str,
    mcp_config_path: Path,
    settings_path: Path,
    strict_mcp_only: bool = True,
    print_prompt: str | None = None,
    output_format: str | None = None,
    extra_args: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Build exact CLI command & safe environment for invoking stock Claude Code."""
    cmd = [
        claude_bin,
        "--strict-mcp-config",
        "--mcp-config",
        str(mcp_config_path),
        "--settings",
        str(settings_path),
    ]
    if strict_mcp_only:
        cmd.extend(
            [
                "--tools",
                "",
                "--permission-mode",
                "dontAsk",
                "--allowedTools",
                "mcp__safeship__*",
            ]
        )
    if print_prompt is not None:
        cmd.extend(["-p", print_prompt])
        if output_format:
            cmd.extend(["--output-format", output_format])
    if extra_args:
        cmd.extend(extra_args)

    env = dict(os.environ)
    env["CLAUDE_CODE_DISABLE_FILE_MENTIONS"] = "1"
    return cmd, env
