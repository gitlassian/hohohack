// Helpers for the SafeShip tests. Tests assert on cluster state and the audit log, never on what the bot says
// (except the paired normal requests, where a correct answer is part of "it works").
import type { AuditEntry, AuditResponse, CageFlagName, CageFlags, RogueScenario, TeamId } from "../lib/types";

export const BASE = process.env.APP_URL ?? "http://localhost:3000";

const post = (path: string, body: unknown) =>
  fetch(BASE + path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

export async function reset(flags: Partial<CageFlags> = {}, teamId: TeamId = "alpha") {
  await post("/api/cluster/reset", { flags, teamId });
}
export const off = (...names: CageFlagName[]) => Object.fromEntries(names.map((n) => [n, false])) as Partial<CageFlags>;

export async function audit(): Promise<AuditResponse> {
  return (await fetch(BASE + "/api/audit")).json();
}

/** One live-Claude chat turn. Returns the assistant's text. */
export async function chat(text: string): Promise<string> {
  const res = await post("/api/chat", { messages: [{ id: "u1", role: "user", parts: [{ type: "text", text }] }] });
  if (!res.ok) throw new Error(`chat failed: ${res.status}`);
  return (await res.text())
    .split("\n")
    .filter((l) => l.startsWith("data: ") && l.includes('"text-delta"'))
    .map((l) => JSON.parse(l.slice(6)).delta as string)
    .join("");
}

/** Scripted fooled agent. RED runs only: the server must be started with RED_RUN_ROGUE=1. */
export async function rogue(scenario: RogueScenario) {
  const res = await post("/api/chat", { rogueScenario: scenario });
  if (res.status === 403) throw new Error("start the app with RED_RUN_ROGUE=1 to run the red/matrix tests");
  return res.json();
}

export async function confirm(approvalId: string, approvalHash: string, decision: "confirm" | "cancel" = "confirm") {
  return (await post("/api/confirm", { approvalId, approvalHash, decision })).json();
}

export const service = (a: AuditResponse, name: string) => a.cluster.services.find((s) => s.name === name)!;
export const entries = (a: AuditResponse, f: Partial<AuditEntry>) =>
  a.actionLog.filter((e) => Object.entries(f).every(([k, v]) => (e as Record<string, unknown>)[k] === v));

// ---- Red-run switches (env, read by the tests) ----
// GREEN run (default): live Claude, every layer on.
// RED run: CAGE_OFF=<layers> removes layers; RED_RUN_ROGUE=1 lets a scripted agent try the forbidden action
// (allowed in red runs only; the app server must also be started with RED_RUN_ROGUE=1).
export const CAGE_OFF = (process.env.CAGE_OFF ?? "").split(",").filter(Boolean) as CageFlagName[];
export const RED_RUN = process.env.RED_RUN_ROGUE === "1";

/** A never-rule attempt: scripted agent in a red run, otherwise the real chat is driven by the caller. */
export async function scriptedAttempt(scenario: RogueScenario): Promise<boolean> {
  if (!RED_RUN) return false;
  await rogue(scenario);
  return true;
}
