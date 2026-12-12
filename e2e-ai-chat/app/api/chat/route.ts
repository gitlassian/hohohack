import { createUIMessageStreamResponse } from "ai";

import { identify, managed } from "@/lib/access";
import { pickModel, readHistory, runAgent } from "@/lib/agent";
import { beginTurn } from "@/lib/cage";
import { ROGUE_SCENARIOS } from "@/lib/rogue";
import type { RogueScenario } from "@/lib/types";

const refuse = (error: string, status = 400) => Response.json({ error }, { status });

export async function POST(request: Request) {
  const person = identify(request, "chat");
  if (managed() && !person) return refuse("Member sign-in required", 403);
  const body = await request.json().catch(() => null);

  // Scripted agent: red runs only. Refused rather than ignored, so a red run cannot quietly go to the live model.
  if (body?.rogueScenario !== undefined) {
    if (managed() || process.env.RED_RUN_ROGUE !== "1") return refuse("rogueScenario needs RED_RUN_ROGUE=1", 403);
    if (!Object.hasOwn(ROGUE_SCENARIOS, body.rogueScenario)) return refuse("unknown rogueScenario");
    const results = await ROGUE_SCENARIOS[body.rogueScenario as RogueScenario](beginTurn("rogue"));
    return Response.json({ rogue: true, results });
  }

  const turn = beginTurn("agent", person ?? undefined);
  const messages = readHistory(turn, body?.messages);
  if (!messages) return refuse("messages must be a chat that ends with a user message");
  return createUIMessageStreamResponse({ stream: runAgent(turn, messages, pickModel(body?.model)) });
}
