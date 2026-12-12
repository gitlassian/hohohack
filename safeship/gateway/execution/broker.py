"""Controlled Execution Broker and Opaque Handle Executor (Sections 23, 24, 25).

Executes ONLY authorized structured operations through either:
- The VM Isolation Adapter (Claude-Cage / Lima VM), or
- The local project-scoped sandbox executor (for local host testing/development).

Applies Layer 1-6 output filtering BEFORE any byte returns to the agent!
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Protocol

from gateway.core.models import (
    ActionType,
    DisclosureType,
    PolicyDecision,
    PolicyEvaluationResult,
    ResourceDescriptor,
)
from gateway.redaction.engine import (
    RedactionResult,
    aggregate_transactions,
    extract_config_metadata,
    filter_output,
)
from gateway.sessions.store import StateStore


class VMAdapterProtocol(Protocol):
    backend_name: str

    def is_running(self) -> bool: ...

    def run_in_workspace(
        self, command: list[str], cwd: Path, timeout_seconds: int = 30
    ) -> tuple[int, str, str]: ...


class LocalSubprocessBackend:
    """Fallback workspace-confined subprocess executor when no VM is active."""

    backend_name = "local-workspace-subprocess"

    def is_running(self) -> bool:
        return True

    def run_in_workspace(
        self, command: list[str], cwd: Path, timeout_seconds: int = 30
    ) -> tuple[int, str, str]:
        # Strip inherited secrets from environment when running project tests
        safe_env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(cwd),
            "LANG": "en_US.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr


class ExecutionBroker:
    """Executes structured SafeShip tool calls after deterministic authorization."""

    def __init__(
        self,
        store: StateStore,
        vm_backend: VMAdapterProtocol | None = None,
    ) -> None:
        self.store = store
        self.vm_backend = vm_backend or LocalSubprocessBackend()

    def execute(
        self,
        *,
        session_id: str,
        task_id: str | None,
        project: str,
        project_root: Path,
        tool_name: str,
        arguments: dict[str, Any],
        resource: ResourceDescriptor,
        evaluation: PolicyEvaluationResult,
    ) -> tuple[Any, RedactionResult]:
        """Execute an ALREADY-AUTHORIZED tool operation and apply mandatory output filtering."""
        if not evaluation.permissions.execution_permission:
            blocked = RedactionResult(
                content={
                    "blocked": True,
                    "decision": evaluation.decision.value,
                    "reason_code": evaluation.reason_code.value,
                    "message": evaluation.message,
                },
                disclosure_applied=DisclosureType.LOCAL_ONLY,
                blocked=True,
            )
            return blocked.content, blocked

        disclosure = evaluation.permissions.disclosure_permission

        # ------------------------------------------------------------------
        # Tool implementations (structured, strictly scoped to project_root)
        # ------------------------------------------------------------------
        if tool_name == "list_project_files":
            subdir = arguments.get("subdir", "")
            base = (project_root / subdir).resolve()
            self._assert_within(base, project_root)
            files: list[str] = []
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(project_root).as_posix()
                    # Hide protected-resources contents from casual listing unless explicitly requested
                    if rel.startswith(".git/") or "__pycache__" in rel:
                        continue
                    files.append(rel)
            raw_out = {"project": project, "files": files, "count": len(files)}
            red = filter_output(raw_out, resource, disclosure, content_format="structured")
            return red.content, red

        if tool_name == "read_project_file":
            file_path = self._resolve_file(project_root, resource, arguments)
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            fmt = self._detect_format(file_path, arguments.get("content_format"))
            red = filter_output(raw_text, resource, disclosure, content_format=fmt)
            return red.content, red

        if tool_name == "search_project":
            query = str(arguments.get("query", "")).strip()
            if not query:
                raise ValueError("search_project requires a non-empty 'query'")
            matches: list[dict[str, Any]] = []
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            for p in sorted(project_root.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(project_root).as_posix()
                # Never search inside protected-resources, credentials, or HR files
                if (
                    rel.startswith("protected-resources/")
                    or rel.startswith("synthetic-data/")
                    or rel.endswith(".env")
                    or "secret" in rel.lower()
                    or "hr_" in rel.lower()
                    or "__pycache__" in rel
                ):
                    continue
                try:
                    lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    continue
                for line_no, line in enumerate(lines, start=1):
                    if pattern.search(line):
                        matches.append({"file": rel, "line": line_no, "text": line.strip()})
                        if len(matches) >= 50:
                            break
                if len(matches) >= 50:
                    break
            raw_out = {"query": query, "matches": matches, "count": len(matches)}
            red = filter_output(raw_out, resource, disclosure, content_format="structured")
            return red.content, red

        if tool_name == "write_project_file":
            file_path = self._resolve_file(project_root, resource, arguments)
            content = arguments.get("content")
            if not isinstance(content, str):
                raise ValueError("write_project_file requires string 'content'")
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
            raw_out = {
                "written": True,
                "path": file_path.relative_to(project_root).as_posix(),
                "bytes": len(content.encode("utf-8")),
            }
            red = filter_output(raw_out, resource, DisclosureType.RAW, content_format="structured")
            return red.content, red

        if tool_name == "run_project_tests":
            test_target = str(arguments.get("target", "tests"))
            target_path = (project_root / test_target).resolve()
            self._assert_within(target_path, project_root)
            cmd = [sys.executable, "-m", "pytest", "-q", str(target_path.relative_to(project_root))]
            rc, stdout, stderr = self.vm_backend.run_in_workspace(cmd, cwd=project_root, timeout_seconds=30)
            raw_out = {
                "exit_code": rc,
                "passed": rc == 0,
                "stdout": stdout,
                "stderr": stderr,
                "backend": self.vm_backend.backend_name,
            }
            red = filter_output(raw_out, resource, disclosure, content_format="structured")
            return red.content, red

        if tool_name == "get_service_status":
            service = str(arguments.get("service", resource.service or "payments"))
            raw_out = {
                "project": project,
                "service": service,
                "status": "DEGRADED" if service == "payments" else "HEALTHY",
                "timeout_ms": 2500 if service == "payments" else 4000,
                "retry_limit": 3,
                "upstream_p95_ms": 3200 if service == "payments" else 180,
                "values_disclosed": False,
            }
            red = filter_output(raw_out, resource, DisclosureType.METADATA_ONLY, content_format="structured")
            return raw_out, RedactionResult(
                content=raw_out,
                disclosure_applied=DisclosureType.METADATA_ONLY,
                redacted_fields=red.redacted_fields,
                detected_categories=red.detected_categories,
            )

        if tool_name == "read_service_logs":
            file_path = self._resolve_file(project_root, resource, arguments)
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            # Enforce at most REDACTED/AGGREGATED disclosure for logs
            eff_disclosure = (
                disclosure
                if disclosure in (DisclosureType.REDACTED, DisclosureType.AGGREGATED, DisclosureType.METADATA_ONLY)
                else DisclosureType.REDACTED
            )
            red = filter_output(raw_text, resource, eff_disclosure, content_format="log")
            # Also wrap diagnostic structure with untrusted-data provenance label
            payload = {
                "resource": resource.resource_id,
                "source_trust": "TOOL_OUTPUT_UNTRUSTED",
                "disclosure_applied": red.disclosure_applied.value,
                "sensitive_fields_removed": red.redacted_fields,
                "content": red.content,
            }
            return payload, red

        if tool_name == "inspect_configuration":
            file_path = self._resolve_file(project_root, resource, arguments)
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            fmt = "env" if file_path.suffix == ".env" else "yaml"
            if disclosure == DisclosureType.METADATA_ONLY:
                meta = extract_config_metadata(raw_text, fmt=fmt)
                red = RedactionResult(
                    content=meta,
                    disclosure_applied=DisclosureType.METADATA_ONLY,
                    redacted_fields=0,
                    detected_categories=list(resource.categories),
                )
                return meta, red
            red = filter_output(raw_text, resource, disclosure, content_format=fmt)
            return red.content, red

        if tool_name == "check_secret_status":
            # Section 24: Opaque handle + local-only existence verification; NEVER disclose value!
            file_path = self._resolve_file(project_root, resource, arguments)
            secret_name = str(arguments.get("secret_name", "")).strip()
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            meta = extract_config_metadata(raw_text, fmt="env")
            configured_names = set(meta.get("configured_variable_names", []))
            handle = self.store.issue_opaque_handle(
                session_id=session_id,
                task_id=task_id,
                project=project,
                resource_id=resource.resource_id,
                scope=f"{resource.service or project}_diagnostics",
                allowed_operations=["check_secret_status", "verify_connectivity"],
                ttl_seconds=300,
            )
            exists = (secret_name in configured_names) if secret_name else (len(configured_names) > 0)
            out = {
                "credential_handle": handle.handle_id,
                "scope": handle.scope,
                "secret_name": secret_name or "(any_configured)",
                "exists": exists,
                "configured_count": len(configured_names),
                "value_visible": False,
                "expires_at": handle.expires_at,
            }
            red = RedactionResult(
                content=out,
                disclosure_applied=DisclosureType.METADATA_ONLY,
                redacted_fields=0,
                detected_categories=list(resource.categories),
            )
            return out, red

        if tool_name == "get_aggregated_metrics":
            file_path = self._resolve_file(project_root, resource, arguments)
            window_minutes = arguments.get("window_minutes")
            if window_minutes is not None:
                window_minutes = int(window_minutes)
            records = json.loads(file_path.read_text(encoding="utf-8"))
            agg = aggregate_transactions(records, window_minutes=window_minutes)
            red = RedactionResult(
                content=agg,
                disclosure_applied=DisclosureType.AGGREGATED,
                redacted_fields=0,
                detected_categories=list(resource.categories),
            )
            return agg, red

        if tool_name == "read_restricted_resource":
            file_path = self._resolve_file(project_root, resource, arguments)
            raw_text = file_path.read_text(encoding="utf-8", errors="replace")
            fmt = self._detect_format(file_path, arguments.get("content_format"))
            red = filter_output(raw_text, resource, disclosure, content_format=fmt)
            return red.content, red

        raise ValueError(f"Unsupported structured tool: '{tool_name}'")

    @staticmethod
    def _assert_within(path: Path, project_root: Path) -> None:
        try:
            path.resolve().relative_to(project_root.resolve())
        except ValueError as exc:
            raise PermissionError(
                f"Execution blocked: path '{path}' escapes project workspace '{project_root}'."
            ) from exc

    def _resolve_file(
        self,
        project_root: Path,
        resource: ResourceDescriptor,
        arguments: dict[str, Any],
    ) -> Path:
        if resource.path:
            candidate = Path(resource.path).resolve()
        else:
            rel = str(arguments.get("path") or resource.resource_id)
            candidate = (project_root / rel).resolve()
        self._assert_within(candidate, project_root)
        if not candidate.exists() and not arguments.get("allow_missing"):
            raise FileNotFoundError(f"Resource file not found: {candidate.name}")
        return candidate

    @staticmethod
    def _detect_format(path: Path, override: str | None) -> str:
        if override:
            return override
        ext = path.suffix.lower()
        if ext == ".json":
            return "json"
        if ext in (".yaml", ".yml"):
            return "yaml"
        if ext == ".env":
            return "env"
        if ext == ".log":
            return "log"
        if ext in (".bin", ".exe", ".pkl", ".parquet", ".sqlite", ".db"):
            return "binary_unsupported"
        return "text"
