import { connection } from "next/server";

import { snapshot } from "@/lib/cage";

export async function GET() {
  // Without this, Next.js may prerender the route at build time and serve a frozen audit.
  await connection();
  return Response.json(snapshot());
}
