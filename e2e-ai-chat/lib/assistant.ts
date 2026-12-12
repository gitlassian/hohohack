import { anthropic } from "@ai-sdk/anthropic";
import { tool, type InferUITools, type UIMessage } from "ai";
import { z } from "zod";

import { findOrder } from "@/lib/orders";

// A plain "provider/model" string goes through the Vercel AI Gateway. A cheap model, so a conversation costs a fraction of a cent.
// Live Claude via the Anthropic API (ANTHROPIC_API_KEY in .env.local, never committed).
export const MODEL = process.env.SAFESHIP_MODEL ?? "claude-sonnet-5-5"; // id string shown in the UI
export const chatModel = anthropic(MODEL);

// The policy holds facts a model can't guess, so a right answer shows it read them.
export const INSTRUCTIONS = `You are the support assistant of the e2e Store, an online shop.
Answer in plain text, without Markdown, in at most three sentences.
Only help with the store: its product, shipping, returns, sizes, and orders. If a request is about anything else, politely decline it in one sentence and say what you can help with. Don't do any part of it.
For any question about an order, look it up with the lookUpOrder tool and answer from what it returns. Never guess an order's status. If there is no order with that number, say so.

The store's policy:
- The store sells one product, the e2e T-shirt: $20, unisex, in sizes XS to XXL.
- Shipping is free on orders of $50 or more. Otherwise standard shipping costs $5 and takes 3 to 5 business days. Express shipping always costs $15, free shipping or not, and takes 1 to 2 business days.
- Unworn T-shirts can be returned within 45 days of delivery, with a free return label. Refunds take 5 business days.`;

export const tools = {
  lookUpOrder: tool({
    description: "Look up an e2e Store order by its number.",
    inputSchema: z.object({ orderNumber: z.string().describe("The order number, like E2E-1001") }),
    execute: async ({ orderNumber }) => findOrder(orderNumber),
  }),
};

// The AI Gateway generation id of each step, for the tests to look up.
export type ChatMessage = UIMessage<{ generationIds?: string[] }, never, InferUITools<typeof tools>>;
