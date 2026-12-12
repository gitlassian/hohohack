import { connection } from "next/server";
import { state } from "@/lib/state";
import type { AuditResponse } from "@/lib/types";

export async function GET() {
  await connection(); // always live state, never prerendered
  const s = state();
  const body: AuditResponse = {
    cluster: s.cluster,
    actionLog: s.audit,
    flags: s.flags,
    teamId: s.teamId,
    pending: s.pending.filter((p) => p.teamId === s.teamId),
  };
  return Response.json(body);
}
