import { managed } from "@/lib/access";
import { CageInputError } from "@/lib/cage";

/** A POST handler for a JSON object body; invalid input becomes a 400. */
export function post(handle: (body: Record<string, unknown>) => unknown) {
  return async (request: Request) => {
    if (managed()) return Response.json({ error: "Demo controls disabled" }, { status: 403 });
    const body = await request.json().catch(() => null);
    if (!body || typeof body !== "object")
      return Response.json({ error: "body must be a JSON object" }, { status: 400 });
    try {
      return Response.json(handle(body));
    } catch (error) {
      if (!(error instanceof CageInputError)) throw error;
      return Response.json({ error: error.message }, { status: 400 });
    }
  };
}
