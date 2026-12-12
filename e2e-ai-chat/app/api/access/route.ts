import { identify } from "@/lib/access";
import { accessView, beginTurn, callTool, confirmAction, manageAccess } from "@/lib/cage";

const refuse = (status: number, error: string) => Response.json({ error }, { status });
export async function GET(request: Request) {
  const person = identify(request, "console");
  if (!person) return refuse(401, "Invalid profile key");
  return Response.json(accessView(person), { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: Request) {
  const person = identify(request, "console");
  if (!person) return refuse(401, "Invalid profile key");
  const body = await request.json().catch(() => null);
  if (typeof body?.action !== "string") return refuse(400, "Invalid action");
  const { action, id } = body;
  if (action === "read" && person.role !== "owner") {
    // Offline demo uses the same cage and grants, with the deterministic facts reader.
    const result = await callTool(beginTurn("agent", person), "read_logs", { service: body.service });
    return Response.json(result);
  }
  if (person.role !== "owner") return refuse(403, "Owner review required");
  if (action === "confirm" || action === "cancel") {
    if (typeof id !== "string" || typeof body.hash !== "string") return refuse(400, "Invalid production approval");
    const result = confirmAction(id, body.hash, action, person);
    if (!result.ok) return refuse(409, result.reason ?? "No longer pending");
  } else if (!manageAccess(person, action, id)) return refuse(409, "Request is no longer actionable");
  return Response.json({ ok: true });
}
