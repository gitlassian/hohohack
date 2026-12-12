import { identify, managed } from "@/lib/access";
import { mcpHandler } from "@/lib/mcp";

const { fetch } = mcpHandler();

export function POST(request: Request) {
  if (!managed()) return fetch(request);
  const person = identify(request, "mcp");
  if (!person) return Response.json({ error: "Member sign-in required" }, { status: 403 });
  return mcpHandler(undefined, person).fetch(request);
}
