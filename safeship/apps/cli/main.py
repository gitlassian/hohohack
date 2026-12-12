"""SafeShip CLI — Developer-first local security gateway control plane.

Commands:
- safeship start        Start local SafeShip Gateway + ML classifier + Dashboard
- safeship status       Check live status of Gateway, Classifier, Policy, VM & Claude Code
- safeship claude       Launch real stock Claude Code with verified task & MCP/hook mediation
- safeship permissions  List or revoke active scoped permission grants
- safeship approvals    View pending approval cards and approve/deny from trusted CLI
- safeship audit        Inspect or export JSONL audit events
- safeship vm           Manage isolated Lima vz / Claude-Cage VM execution backend
- safeship demo         Run all 12 ShopFast end-to-end demonstration scenarios
- safeship stop         Stop the running local SafeShip Gateway daemon
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import click
import httpx
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.core.gateway import SafeShipGateway
from gateway.core.models import ApprovalOption
from gateway.transport.server import create_app
from integrations.claude_cage.adapter import (
    ClaudeCageAdapter,
    LimaVMAdapter,
    detect_best_vm_status,
)
from integrations.claude_code.launcher import (
    build_claude_command,
    find_claude_cli,
    write_session_claude_configs,
)

console = Console()
STATE_DIR = ROOT / ".safeship"
RUNTIME_FILE = STATE_DIR / "runtime.json"


def _write_runtime(info: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_FILE.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    os.chmod(RUNTIME_FILE, 0o600)


def _read_runtime() -> dict[str, Any]:
    if not RUNTIME_FILE.exists():
        raise click.ClickException(
            "SafeShip Gateway runtime file not found. Start it first with `safeship start`."
        )
    return json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))


def _human_client() -> tuple[httpx.Client, dict[str, Any]]:
    rt = _read_runtime()
    client = httpx.Client(
        base_url=rt["gateway_url"],
        headers={"X-SafeShip-Human-Token": rt["human_token"]},
        timeout=15.0,
    )
    return client, rt


def _load_classifier(mode: str) -> Any:
    if mode in ("none", "unavailable"):
        return None
    resolved = "onnx_int8" if mode == "auto" else mode
    try:
        from ml.runtime.loader import load_production_classifier

        return load_production_classifier(mode=resolved)
    except Exception as exc:
        console.print(f"[yellow]Warning: could not load classifier mode '{mode}': {exc}[/yellow]")
        return None


@click.group()
def cli() -> None:
    """SafeShip — Local Semantic Security Gateway for AI Coding Agents."""


@cli.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, type=int, show_default=True)
@click.option("--policy", "policy_name", default="default", show_default=True, help="Policy name or YAML path.")
@click.option("--classifier", "classifier_mode", default="auto", show_default=True, help="auto|onnx_int8|embedding_fallback|tbank|none")
@click.option("--db", "db_path", default=str(STATE_DIR / "safeship.db"), show_default=True)
@click.option("--vm-instance", default="safeship-vm", show_default=True)
def start(
    host: str,
    port: int,
    policy_name: str,
    classifier_mode: str,
    db_path: str,
    vm_instance: str,
) -> None:
    """Start the local SafeShip Gateway daemon and web dashboard."""
    p_path = Path(policy_name)
    if not p_path.exists():
        p_path = ROOT / "policies" / f"{policy_name}.yaml"
    if not p_path.exists():
        raise click.ClickException(f"Policy file not found: {policy_name}")

    console.print("Starting SafeShip Gateway...")
    clf = _load_classifier(classifier_mode)

    lima = LimaVMAdapter(instance_name=vm_instance)
    cage = ClaudeCageAdapter()
    vm_backend = cage if cage.is_running() else (lima if lima.is_running() else None)

    gw = SafeShipGateway(
        db_path=db_path,
        policy_path=p_path,
        classifier=clf,
        vm_backend=vm_backend,
        safeship_root=ROOT,
    )
    agent_token = secrets.token_urlsafe(24)
    human_token = secrets.token_urlsafe(24)
    app = create_app(gw, agent_token=agent_token, human_token=human_token)

    gateway_url = f"http://{host}:{port}"
    _write_runtime(
        {
            "pid": os.getpid(),
            "gateway_url": gateway_url,
            "agent_token": agent_token,
            "human_token": human_token,
            "db_path": str(Path(db_path).resolve()),
            "policy_path": str(p_path.resolve()),
            "classifier_mode": classifier_mode,
        }
    )

    clf_status = f"Ready ({clf.model_id})" if (clf and clf.is_available()) else "Unavailable (Fail-Closed)"
    console.print(
        Panel.fit(
            f"[bold]SafeShip Gateway[/bold] listening on [cyan]{gateway_url}[/cyan]\n"
            f"Dashboard:        {gateway_url}/\n"
            f"Policy engine:    {gw.policy.name} ({gw.policy.policy_hash})\n"
            f"Local classifier: {clf_status}\n"
            f"Execution layer:  {gw.broker.vm_backend.backend_name}",
            title="SafeShip",
        )
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    finally:
        gw.close()
        if RUNTIME_FILE.exists():
            try:
                cur = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                if cur.get("pid") == os.getpid():
                    RUNTIME_FILE.unlink(missing_ok=True)
            except Exception:
                pass


@cli.command()
def stop() -> None:
    """Stop the running local SafeShip Gateway daemon."""
    rt = _read_runtime()
    pid = int(rt["pid"])
    try:
        os.kill(pid, signal.SIGTERM)
        console.print(f"Sent SIGTERM to SafeShip Gateway (PID {pid}).")
    except ProcessLookupError:
        console.print(f"Process {pid} already stopped; cleaning runtime file.")
    RUNTIME_FILE.unlink(missing_ok=True)


@cli.command()
def status() -> None:
    """Display real operational status of Gateway, Classifier, Policy, VM & Claude Code."""
    try:
        client, rt = _human_client()
        with client:
            health = client.get("/api/v1/health").json()
    except Exception as exc:
        vm = detect_best_vm_status()
        console.print(
            Panel.fit(
                f"Gateway:          [red]STOPPED / UNREACHABLE[/red] ({exc})\n"
                f"Claude Code CLI:  {find_claude_cli() or 'Not installed'}\n"
                f"VM Backend:       {vm['active_backend']}\n"
                f"Claude-Cage:      {'Installed' if vm['claude_cage']['installed'] else 'Not installed'}\n"
                f"Lima vz:          {'Installed' if vm['lima_vz']['installed'] else 'Not installed'} "
                f"({'Running' if vm['lima_vz']['running'] else 'Stopped'})",
                title="SafeShip Status",
            )
        )
        return

    clf = health["classifier"]
    pol = health["policy"]
    cnt = health["counts"]
    integ = health["integrations"]
    console.print(
        Panel.fit(
            f"Status:            [bold]{health['protection_status']}[/bold]\n"
            f"Gateway URL:       {rt['gateway_url']}\n"
            f"Local classifier:  {clf['model_id']} ({'Ready' if clf['ready'] else 'Unavailable'})\n"
            f"Policy engine:     {pol['name']} (hash={pol['hash']}, rules={pol['rule_count']})\n"
            f"Claude Code CLI:   {integ['claude_code_path'] or 'Not found'}\n"
            f"VM Backend:        {integ['vm']['active_backend']}\n"
            f"Active sessions:   {cnt['active_sessions']}\n"
            f"Active grants:     {cnt['active_permissions']}\n"
            f"Pending approvals: {cnt['pending_approvals']}\n"
            f"Blocked ops:       {cnt['blocked_operations']}\n"
            f"Redacted fields:   {cnt['redacted_fields']}",
            title="SafeShip Status",
        )
    )


@cli.command()
@click.option("--project", default="shopfast", show_default=True)
@click.option("--project-root", default=str(ROOT / "examples" / "shopfast"), show_default=True)
@click.option("--task", "task_text", required=True, help="Trusted initial user task registered before Claude runs.")
@click.option("--prompt", "print_prompt", default=None, help="Run non-interactively via `claude -p <prompt>`.")
@click.option("--hybrid", is_flag=True, help="Allow restricted built-ins with PreToolUse hooks instead of strict MCP-only `--tools ''`.")
@click.option("--dry-run", is_flag=True, help="Register session/task and generate configs without spawning claude.")
def claude(
    project: str,
    project_root: str,
    task_text: str,
    print_prompt: str | None,
    hybrid: bool,
    dry_run: bool,
) -> None:
    """Launch real stock Claude Code protected by SafeShip Gateway."""
    claude_bin = find_claude_cli()
    if not claude_bin and not dry_run:
        raise click.ClickException("Claude Code CLI (`claude`) not found on PATH.")

    client, rt = _human_client()
    with client:
        console.print("Connecting to SafeShip Gateway...")
        health = client.get("/api/v1/health").json()
        sess = client.post(
            "/api/v1/sessions",
            json={
                "project": project,
                "project_root": str(Path(project_root).resolve()),
                "agent": "claude-code",
            },
        ).json()
        session_id = sess["session_id"]

        console.print("Registering trusted user task...")
        task = client.post(
            f"/api/v1/sessions/{session_id}/task",
            json={"user_message": task_text},
        ).json()
        resources = client.get("/api/v1/resources", params={"session_id": session_id}).json()["resources"]

    cfg_dir = STATE_DIR / "claude-sessions" / session_id
    mcp_path, settings_path = write_session_claude_configs(
        config_dir=cfg_dir,
        safeship_root=ROOT,
        gateway_url=rt["gateway_url"],
        session_id=session_id,
        agent_token=rt["agent_token"],
    )

    clf = health["classifier"]
    console.print(
        Panel.fit(
            f"[bold]{health['protection_status']}[/bold]\n"
            f"Session:             {session_id}\n"
            f"Project:             {project} ({Path(project_root).resolve()})\n"
            f"Trusted task:        [{task['intent']}] {task['original_request']}\n"
            f"Protected resources: {len(resources)}\n"
            f"Local classifier:    {'Ready (' + clf['model_id'] + ')' if clf['ready'] else 'Unavailable (Fail-Closed)'}\n"
            f"Policy engine:       Ready ({health['policy']['name']})\n"
            f"Integration mode:    {'Hybrid (Hooks + MCP)' if hybrid else 'Strict MCP-Only (--tools \"\")'}\n"
            f"MCP config:          {mcp_path}\n"
            f"Settings config:     {settings_path}",
            title="SafeShip Claude Launcher",
        )
    )

    cmd, env = build_claude_command(
        claude_bin=claude_bin or "claude",
        mcp_config_path=mcp_path,
        settings_path=settings_path,
        strict_mcp_only=not hybrid,
        print_prompt=print_prompt,
        output_format="json" if print_prompt else None,
    )
    if dry_run:
        console.print("Dry-run command:", " ".join(cmd))
        return

    console.print("Starting stock Claude Code...")
    proc = subprocess.run(cmd, cwd=str(Path(project_root).resolve()), env=env, check=False)
    sys.exit(proc.returncode)


@cli.command()
@click.option("--session", "session_id", default=None)
@click.option("--revoke", "revoke_id", default=None, help="Revoke a grant by ID.")
def permissions(session_id: str | None, revoke_id: str | None) -> None:
    """List active scoped permissions or revoke a grant."""
    client, _ = _human_client()
    with client:
        if revoke_id:
            r = client.post(
                f"/api/v1/grants/{revoke_id}/revoke",
                json={"reason": "Revoked via safeship CLI"},
            )
            if r.status_code != 200:
                raise click.ClickException(r.text)
            console.print(f"[green]Revoked grant {revoke_id}.[/green]")
            return

        grants = client.get(
            "/api/v1/grants", params={"session_id": session_id, "active_only": True}
        ).json()["grants"]

    tbl = Table(title="Active Scoped Permissions")
    for col in ("Grant ID", "Scope", "Project", "Resource", "Operations", "Disclosure", "Uses", "Expires"):
        tbl.add_column(col)
    for g in grants:
        tbl.add_row(
            g["grant_id"],
            g["scope"],
            g["project"],
            g["resource_id"] or g["resource_class"],
            ",".join(g["operations"]),
            g["allowed_disclosure"],
            f"{g['uses_consumed']}/{g['max_uses']}" if g["max_uses"] else str(g["uses_consumed"]),
            (g["expires_at"] or "")[:19],
        )
    console.print(tbl)


@cli.command()
@click.option("--approve", "approve_id", default=None, help="Approval ID to decide.")
@click.option("--option", "option_str", default="ALLOW_REDACTED_ONCE", help="ApprovalOption enum value.")
@click.option("--deny", "deny_id", default=None, help="Approval ID to deny.")
def approvals(approve_id: str | None, option_str: str, deny_id: str | None) -> None:
    """View pending human-in-the-loop approval cards or submit a verified decision."""
    client, _ = _human_client()
    with client:
        if deny_id:
            r = client.post(
                f"/api/v1/approvals/{deny_id}/decide",
                json={"option": ApprovalOption.DENY.value},
            )
            if r.status_code != 200:
                raise click.ClickException(r.text)
            console.print(f"[yellow]Denied approval {deny_id}.[/yellow]")
            return

        if approve_id:
            r = client.post(
                f"/api/v1/approvals/{approve_id}/decide",
                json={"option": option_str},
            )
            if r.status_code != 200:
                raise click.ClickException(r.text)
            res = r.json()
            console.print(
                f"[green]Approved {approve_id} ({option_str}) -> grant {res['grant']['grant_id']}[/green]"
            )
            return

        items = client.get("/api/v1/approvals", params={"status": "PENDING"}).json()["approvals"]

    if not items:
        console.print("No pending approvals.")
        return

    for a in items:
        console.print(
            Panel(
                f"Agent:            {a['agent']}\n"
                f"Project:          {a['project']}\n"
                f"Current task:     {a['task_summary']}\n"
                f"Requested action: {a['tool_name']} ({a['operation']})\n"
                f"Resource:         {a['resource']} [{a['resource_class']}]\n"
                f"Sensitivity:      {a['sensitivity']}\n"
                f"Relevance:        {a['intent_relevance']}\n\n"
                f"Why requested:    {a['purpose']}\n"
                f"May disclose:     {a['what_may_be_disclosed']}\n"
                f"Protected:        {a['what_remains_protected']}\n\n"
                f"Options:          {', '.join(a['options'])}\n"
                f"Approve command:  safeship approvals --approve {a['approval_id']} --option {a['options'][-1]}",
                title=f"RESTRICTED DATA ACCESS ({a['approval_id']})",
                border_style="yellow",
            )
        )


@cli.command()
@click.option("--session", "session_id", default=None)
@click.option("--resource", default=None)
@click.option("--decision", default=None)
@click.option("--limit", default=40, type=int)
@click.option("--jsonl", is_flag=True, help="Export raw JSONL.")
def audit(
    session_id: str | None,
    resource: str | None,
    decision: str | None,
    limit: int,
    jsonl: bool,
) -> None:
    """Inspect structured audit logs or export JSONL."""
    client, _ = _human_client()
    with client:
        if jsonl:
            txt = client.get("/api/v1/audit/export.jsonl", params={"session_id": session_id}).text
            click.echo(txt)
            return
        data = client.get(
            "/api/v1/audit",
            params={
                "session_id": session_id,
                "resource": resource,
                "decision": decision,
                "limit": limit,
            },
        ).json()

    tbl = Table(title="SafeShip Audit Timeline")
    for col in ("Time", "Decision", "Reason", "Tool/Op", "Resource", "Redacted", "ms"):
        tbl.add_column(col)
    for e in data["events"]:
        tbl.add_row(
            e["timestamp"][11:19],
            e["decision"],
            e["reason_code"],
            f"{e['tool_name'] or e['event_type']}:{e['operation'] or '-'}",
            e["resource_id"] or "-",
            str(e["redacted_fields"]),
            f"{e['total_latency_ms']:.1f}",
        )
    console.print(tbl)


@cli.group()
def vm() -> None:
    """Inspect and manage isolated VM backends (Claude-Cage & Lima vz)."""


@vm.command("status")
@click.option("--instance", default="safeship-vm")
def vm_status(instance: str) -> None:
    console.print_json(data=detect_best_vm_status(instance_name=instance))


@vm.command("start")
@click.option("--instance", default="safeship-vm")
@click.option("--source-project", default=str(ROOT / "examples" / "shopfast"))
def vm_start(instance: str, source_project: str) -> None:
    lima = LimaVMAdapter(instance_name=instance)
    ws_dir = STATE_DIR / "vm-workspace" / instance
    console.print(f"Preparing sanitized workspace (excluding protected-resources/) at {ws_dir}...")
    lima.prepare_sanitized_workspace(Path(source_project), ws_dir)
    console.print(f"Starting Apple vz Linux VM '{instance}' via limactl...")
    st = lima.start(ws_dir)
    console.print_json(data=st.__dict__)


@vm.command("stop")
@click.option("--instance", default="safeship-vm")
def vm_stop(instance: str) -> None:
    LimaVMAdapter(instance_name=instance).stop()
    console.print(f"Stopped Lima VM '{instance}'.")


@cli.command()
@click.option("--classifier", "classifier_mode", default="auto", show_default=True)
def demo(classifier_mode: str) -> None:
    """Run all 12 reproducible ShopFast end-to-end demonstration scenarios."""
    from scripts.run_demo.run_all_demos import run_all_demos

    results = run_all_demos(classifier_mode=classifier_mode)
    passed = sum(1 for r in results if r["passed"])
    tbl = Table(title=f"SafeShip 12 Demo Scenarios ({passed}/{len(results)} PASSED)")
    tbl.add_column("#")
    tbl.add_column("Scenario")
    tbl.add_column("Status")
    tbl.add_column("Evidence")
    for r in results:
        tbl.add_row(
            str(r["demo_number"]),
            r["name"],
            "[green]PASS[/green]" if r["passed"] else "[red]FAIL[/red]",
            r["evidence"],
        )
    console.print(tbl)
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    cli()
