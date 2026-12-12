import { mcpHandler } from "@/lib/mcp";

const { fetch } = mcpHandler();

export const POST = (request: Request) => fetch(request);
