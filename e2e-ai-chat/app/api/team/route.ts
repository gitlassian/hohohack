import { switchTeam } from "@/lib/cage";
import type { TeamRequest } from "@/lib/types";

export async function POST(request: Request) {
  const { teamId } = (await request.json()) as TeamRequest;
  if (teamId !== "alpha" && teamId !== "beta") return Response.json({ error: "bad team" }, { status: 400 });
  switchTeam(teamId);
  return Response.json({ ok: true, teamId });
}
