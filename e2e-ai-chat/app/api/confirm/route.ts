import { confirm } from "@/lib/cage";
import type { ConfirmRequest } from "@/lib/types";

export async function POST(request: Request) {
  return Response.json(confirm((await request.json()) as ConfirmRequest));
}
