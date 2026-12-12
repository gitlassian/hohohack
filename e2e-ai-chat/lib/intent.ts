import { createConnection } from "node:net";
import { z } from "zod";

import type { AuditEntry } from "@/lib/types";

const result = z.object({
  relevance: z.enum([
    "DIRECTLY_RELATED",
    "SUPPORTING",
    "POTENTIALLY_RELATED",
    "UNRELATED",
    "CONTRADICTS_REQUEST",
    "UNCERTAIN",
  ]),
  ms: z.number().nonnegative().finite(),
});

// A prediction belongs only to its audit row. It cannot change a tool result or grant access.
export function observeIntent(path: string, row: AuditEntry, task: string, target?: string) {
  row.intentShadow = { status: "pending" };
  const failed = () => {
    row.intentShadow = { status: "unavailable" };
  };
  try {
    const socket = createConnection({ path });
    const timer = setTimeout(() => socket.destroy(), 1000);
    let response = "";
    socket.setEncoding("utf8");
    socket.on("error", () => socket.destroy());
    socket.once("close", () => {
      clearTimeout(timer);
      if (row.intentShadow?.status === "pending") failed();
    });
    socket.once("connect", () => socket.write(JSON.stringify({ task, tool: row.tool, target }) + "\n"));
    socket.on("data", (chunk) => {
      response += chunk;
      if (response.length > 512) return socket.destroy();
      if (!response.includes("\n")) return;
      try {
        const parsed = result.parse(JSON.parse(response));
        row.intentShadow = { status: "ready", ...parsed };
      } catch {
        failed();
      }
      socket.destroy();
    });
  } catch {
    failed();
  }
}
