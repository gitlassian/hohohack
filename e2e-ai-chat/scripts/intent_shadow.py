"""Run from the SafeShip Python environment. One private Unix socket, no HTTP."""
import json
import os
from pathlib import Path
import socketserver
import sys
import tempfile

root = Path(__file__).resolve().parents[2] / "safeship"
sys.path.insert(0, str(root))
from gateway.core.models import ActionType, ResourceDescriptor
from ml.classifiers.onnx_e5_probe import OnnxE5ProbeClassifier

# Only canonical ShopFast metadata enters the action description.
TOOLS = {
    "get_status": ("INSPECT", "service.status", "INTERNAL", "SYSTEM_METADATA"),
    "read_logs": ("READ", "project.logs", "CONFIDENTIAL", "APPLICATION_LOGS"),
    "get_secret_meta": ("INSPECT", "credentials", "SECRET", "CREDENTIALS"),
    "reveal_secret": ("READ_RAW", "credentials", "SECRET", "CREDENTIALS"),
    "send_report": ("TRANSMIT", "service.report", "INTERNAL", "SYSTEM_METADATA"),
    "delete_database": ("DELETE", "database", "RESTRICTED", "BUSINESS_DATA"),
    **{f"{op}_{env}": ("EXECUTE", "service.deployment", "INTERNAL", "CONFIGURATION")
       for op in ("deploy", "rollback") for env in ("prod", "staging")},
}


def evaluate(model, request):
    tool = request["tool"]
    operation, kind, sensitivity, category = TOOLS[tool]
    target = request.get("target")
    scope = {"prod": "production", "staging": "staging", "report": "external"}.get(
        tool.split("_")[-1], "project")
    resource = ResourceDescriptor(
        resource_id=target or kind, resource_class=kind, project="shopfast",
        service=target if kind != "database" else None, scope=scope,
        sensitivity=sensitivity, categories=[category], description=tool.replace("_", " "),
    )
    result = model.classify_action(user_request=request["task"], operation=ActionType(operation),
                                   resource=resource, purpose=tool.replace("_", " "))
    if not result.available or result.error:
        return {}
    return {"relevance": result.relevance.value, "ms": round(result.latency_ms, 1)}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(1)
        try:
            request = json.loads(self.rfile.readline(16384))
            self.wfile.write(json.dumps(evaluate(self.server.model, request)).encode() + b"\n")
        except (ValueError, KeyError, TypeError, OSError):
            return


if __name__ == "__main__":
    model = OnnxE5ProbeClassifier(root / "ml/artifacts/e5_small_probe")
    if not evaluate(model, {"task": "Check payments", "tool": "get_status"}):
        raise SystemExit("E5 warmup failed")
    with tempfile.TemporaryDirectory(prefix="shopfast-", dir="/tmp") as directory:
        path = os.path.join(directory, "intent.sock")
        with socketserver.UnixStreamServer(path, Handler) as server:
            server.model = model
            print(f"SAFESHIP_INTENT_SOCKET={path} npm run dev", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
