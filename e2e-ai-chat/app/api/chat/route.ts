import { convertToModelMessages, createUIMessageStreamResponse, isStepCount, streamText, toUIMessageStream, validateUIMessages } from "ai";

import { INSTRUCTIONS, tools, type ChatMessage } from "@/lib/agent";
import { chatModel } from "@/lib/assistant";
import { startTurn } from "@/lib/cage";
import { runRogue } from "@/lib/rogue";
import type { RogueScenario } from "@/lib/types";

export async function POST(request: Request) {
  const body = await request.json();
  startTurn(); // a new user turn clears the untrusted-content taint

  // Scripted rogue agent: RED runs only, and only when explicitly enabled on the server.
  if (body.rogueScenario) {
    if (process.env.RED_RUN_ROGUE !== "1") return Response.json({ error: "rogue disabled" }, { status: 403 });
    const results = await runRogue(body.rogueScenario as RogueScenario);
    return Response.json({ rogue: true, results });
  }

  const messages = await validateUIMessages<ChatMessage>({ messages: body.messages, tools });
  const result = streamText({
    model: chatModel,
    instructions: INSTRUCTIONS,
    messages: await convertToModelMessages(messages),
    tools,
    stopWhen: isStepCount(6),
    maxOutputTokens: 1500,
  });

  return createUIMessageStreamResponse({
    stream: toUIMessageStream({
      stream: result.stream,
      originalMessages: messages,
      onError: (error) => {
        console.error(error);
        return "An error occurred.";
      },
    }),
  });
}
