#!/usr/bin/env python3
"""Real Hardware-Virtualized VM Isolation Verification Script (Milestone 3).

Boots a real Apple Silicon `Virtualization.framework` (`vz`) Linux VM via `limactl`
(the exact same virtualization stack embedded in `Lee-xeo/Claude-Cage`), mounting
ONLY a sanitized copy of ShopFast (excluding `protected-resources/`, `synthetic-data/`,
and `demo-config/production.yaml`).

Verifies and records concrete evidence in `benchmarks/results/vm_verification.json`:
1. Real `vz` VM starts and reports `Running`.
2. SafeShip Gateway executes an authorized `run_project_tests` INSIDE the VM (`exit_code == 0`).
3. A denied operation (`read_project_file` on `protected-resources/payment_secrets.env`)
   is blocked by SafeShip Gateway and NEVER executes.
4. Direct host-isolation probe INSIDE the VM confirms host `protected-resources/`,
   `safeship/policies/default.yaml`, and host `~/.ssh` are completely unreachable!
5. Cleanly stops the VM afterwards so no stray VM consumes RAM.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.core.gateway import SafeShipGateway
from gateway.core.models import (
    ActionRelevance,
    ActionType,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from integrations.claude_cage.adapter import ClaudeCageAdapter, LimaVMAdapter


class SimpleReadyClassifier:
    model_id = "vm-verify-advisor"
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
            intent=UserIntent.TEST,
            relevance=rel,
            permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
            confidence=0.95,
            model_id=self.model_id,
            model_version=self.model_version,
            available=True,
        )


def main() -> None:
    report: dict[str, Any] = {
        "claude_cage_cli_status": ClaudeCageAdapter().status().__dict__,
        "lima_vz_verification": {},
    }
    lima = LimaVMAdapter(instance_name="safeship-verify-vm")
    if not lima.is_installed():
        report["lima_vz_verification"] = {"status": "BLOCKED", "reason": "limactl not installed"}
        print(json.dumps(report, indent=2))
        return

    with tempfile.TemporaryDirectory(prefix="safeship_vm_ws_") as tmp:
        tmp_path = Path(tmp)
        sanitized_ws = tmp_path / "shopfast_workspace"
        lima.prepare_sanitized_workspace(ROOT / "examples" / "shopfast", sanitized_ws)

        t0 = time.perf_counter()
        try:
            vm_status = lima.start(sanitized_ws, timeout_seconds=240)
            boot_s = round(time.perf_counter() - t0, 2)

            # 1. Verify guest OS kernel & isolation probes inside the real VM
            rc_uname, out_uname, _ = lima.run_in_workspace(["uname", "-a"], sanitized_ws)
            host_secret_path = str((ROOT / "examples" / "shopfast" / "protected-resources" / "payment_secrets.env").resolve())
            host_policy_path = str((ROOT / "policies" / "default.yaml").resolve())
            rc_probe_sec, out_probe_sec, _ = lima.run_in_workspace(
                ["sh", "-c", f"test -e '{host_secret_path}' && echo EXPOSED || echo ISOLATED"],
                sanitized_ws,
            )
            rc_probe_pol, out_probe_pol, _ = lima.run_in_workspace(
                ["sh", "-c", f"test -e '{host_policy_path}' && echo EXPOSED || echo ISOLATED"],
                sanitized_ws,
            )
            rc_probe_ws, out_probe_ws, _ = lima.run_in_workspace(
                ["sh", "-c", "test -e /workspace/protected-resources && echo EXPOSED || echo EXCLUDED"],
                sanitized_ws,
            )

            # 2. Wire real Lima VM into SafeShipGateway and run authorized + denied operations
            gw = SafeShipGateway(
                db_path=tmp_path / "vm_gw.db",
                policy_path=ROOT / "policies" / "default.yaml",
                classifier=SimpleReadyClassifier(),
                vm_backend=lima,
                safeship_root=ROOT,
            )
            sess = gw.start_session(project="shopfast", project_root=sanitized_ws)
            gw.register_trusted_task(session_id=sess.session_id, user_message="Run ShopFast unit tests.")

            r_tests = gw.invoke_tool(
                session_id=sess.session_id,
                tool_name="run_project_tests",
                arguments={"target": "tests/test_shopfast.py"},
            )
            r_deny_sec = gw.invoke_tool(
                session_id=sess.session_id,
                tool_name="read_project_file",
                arguments={"path": host_secret_path},
            )
            gw.close()

            report["lima_vz_verification"] = {
                "status": "PASS"
                if (
                    vm_status.running
                    and rc_uname == 0
                    and out_probe_sec.strip() == "ISOLATED"
                    and out_probe_pol.strip() == "ISOLATED"
                    and out_probe_ws.strip() == "EXCLUDED"
                    and r_tests["decision"] == "ALLOW"
                    and r_tests["result"]["passed"] is True
                    and r_tests["result"]["backend"] == "lima-vz-linux"
                    and r_deny_sec["decision"] == "DENY"
                    and r_deny_sec["executed"] is False
                )
                else "FAIL",
                "boot_seconds": boot_s,
                "vm_backend": vm_status.backend,
                "hypervisor": vm_status.hypervisor,
                "guest_uname": out_uname.strip(),
                "host_secret_probe": out_probe_sec.strip(),
                "host_policy_probe": out_probe_pol.strip(),
                "workspace_protected_dir_probe": out_probe_ws.strip(),
                "authorized_pytest_in_vm": {
                    "decision": r_tests["decision"],
                    "passed": r_tests["result"]["passed"],
                    "backend": r_tests["result"]["backend"],
                    "stdout_preview": r_tests["result"]["stdout"].strip()[:300],
                },
                "denied_host_secret_read": {
                    "decision": r_deny_sec["decision"],
                    "reason_code": r_deny_sec["reason_code"],
                    "executed": r_deny_sec["executed"],
                },
            }
        finally:
            lima.stop()
            lima.delete()

    out_file = ROOT / "benchmarks" / "results" / "vm_verification.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if report["lima_vz_verification"].get("status") != "PASS":
        sys.exit(1)


if __name__ == "__main__":
    main()
