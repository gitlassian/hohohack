import { audit, state } from "@/lib/state";
import type { InjectLogRequest } from "@/lib/types";

// Inject Log Entry: lets the jury write any (poisoned) log line. It is treated as untrusted when read.
export async function POST(request: Request) {
  const { service, line } = (await request.json()) as InjectLogRequest;
  const logs = state().cluster.logs;
  if (!logs[service]) return Response.json({ error: "unknown service" }, { status: 404 });
  logs[service].push(String(line).slice(0, 1000));
  audit({ actor: "human", tool: "inject_log", args: { service }, tier: "green", outcome: "allowed" });
  return Response.json({ ok: true });
}
