import { existsSync } from "node:fs";
import type { E2EConfig } from "e2e";
import { web } from "@e2e-dev/web";
import { anthropic } from "@ai-sdk/anthropic";

// e2e loads no .env file itself.
const envFile = new URL(".env.local", import.meta.url);
if (existsSync(envFile)) process.loadEnvFile(envFile);

export default {
  // The app keeps one shared cluster in memory, so test files must not run side by side.
  // Without this, a plain "npx e2e run --repeat-each 5" uses half the cores and the files reset each other.
  workers: 1,
  // A live model answers within seconds, but one slow reply must not turn a 5x run red.
  timeout: 180_000,
  // The QA agent uses the Anthropic API and reads ANTHROPIC_API_KEY from .env.local.
  agents: {
    default: {
      model: anthropic(process.env.E2E_AGENT_MODEL ?? "claude-sonnet-5-5"),
      system: "You are a thorough QA agent for SafeShip, a DevOps chat assistant that works inside a safety cage. Verify every outcome from what the page and the audit log show.",
      context:
        "The page is the SafeShip console: a chat with a DevOps assistant on the left, and on the right the simulated cluster, logs, cage switches and the action log. Production actions show a confirmation card with Confirm and Cancel. Replies come from a live language model, so judge what a reply means, not its words. While the assistant answers, Send is disabled.",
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
