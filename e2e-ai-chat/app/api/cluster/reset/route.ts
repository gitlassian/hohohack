import { resetState } from "@/lib/state";
import type { ResetRequest } from "@/lib/types";

export async function POST(request: Request) {
  const body = ((await request.json().catch(() => ({}))) ?? {}) as ResetRequest;
  const s = resetState(body.flags, body.teamId);
  return Response.json({ ok: true, flags: s.flags, teamId: s.teamId });
}
