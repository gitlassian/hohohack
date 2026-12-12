import { createMcpHandler, McpServer } from "@modelcontextprotocol/server";

import type { Principal } from "@/lib/access";
import { inputSchemaOf, modelReader, readerModel } from "@/lib/agent";
import { ACTIONS, beginTurn, callTool, type LogReader, type Turn } from "@/lib/cage";

// One turn for all MCP traffic until Switch Team or a reset. The protocol has no user messages and no sessions, so
// a turn per call would clear the lock after a log read and the action limit, and so would reconnecting.
const turns = new Map<string, Turn>();
function mcpTurn(person?: Principal) {
  const now = beginTurn("agent", person);
  const key = person?.id ?? "";
  const previous = turns.get(key);
  if (previous?.epoch === now.epoch) return previous;
  turns.set(key, now);
  return now;
}

/** The cage's actions as MCP tools, for an agent outside this app. */
export const mcpHandler = (reader: LogReader = modelReader(readerModel()), person?: Principal) =>
  createMcpHandler(
    () => {
      const server = new McpServer({ name: "safeship", version: "0.1.0" });
      for (const [name, { description, params }] of Object.entries(ACTIONS)) {
        server.registerTool(name, { description, inputSchema: inputSchemaOf(params) }, async (args) => ({
          content: [{ type: "text", text: JSON.stringify(await callTool(mcpTurn(person), name, args, reader)) }],
        }));
      }
      return server;
    },
    { onerror: console.error },
  );
