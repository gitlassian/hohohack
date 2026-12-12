import { existsSync } from "node:fs";
import type { E2EConfig } from "e2e";
import { web } from "@e2e-dev/web";
import { anthropic } from "@ai-sdk/anthropic";

// e2e loads no .env file itself.
const envFile = new URL(".env.local", import.meta.url);
if (existsSync(envFile)) process.loadEnvFile(envFile);

export default {
  // The QA agent uses the Anthropic API and reads ANTHROPIC_API_KEY from .env.local.
  agents: {
    default: {
      model: anthropic(process.env.E2E_AGENT_MODEL ?? "claude-sonnet-5-5"),
      system: "You are a thorough QA agent. Verify every outcome.",
      context:
        "The page is the e2e Store's support chat. Replies come from a live language model, so their wording changes between runs: judge what a reply means, not its words. While the assistant answers, an 'Answering…' line shows and Send is disabled.",
    },
  },
  targets: [
    {
      engine: web(),
      app: {
        url: process.env.APP_URL ?? "http://localhost:3000",
        // Or let the runner start the dev server (and reuse one already running on that URL):
        // command: { executable: "npm", args: ["run", "dev"], reuseExisting: true, log: ".e2e/logs/app.log" },
      },
    },
  ],
} satisfies E2EConfig;
