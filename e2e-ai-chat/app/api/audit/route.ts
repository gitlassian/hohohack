import { connection } from "next/server";

import { managed } from "@/lib/access";
import { snapshot } from "@/lib/cage";

export async function GET() {
  // Without this, Next.js may prerender the route at build time and serve a frozen audit.
  await connection();
  if (managed()) return Response.json({ error: "Use the managed console" }, { status: 403 });
  return Response.json(snapshot());
}
