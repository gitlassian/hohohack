import { createHash, randomUUID } from "node:crypto";
import { z } from "zod";
import type { AuditEntry } from "@/lib/types";

const profile = z.object({
  id: z.string().regex(/^[A-Za-z0-9_-]{1,32}$/),
  role: z.enum(["intern", "developer", "owner"]),
  limit: z.number().int().min(1).max(1000),
  token: z.string().regex(/^[a-zA-Z0-9_-]{32,128}$/),
});
export type Member = Omit<z.infer<typeof profile>, "token">;
export type Principal = Member & { channel: "chat" | "mcp" | "console" };
export const managed = () => process.env.SAFESHIP_MEMBERS !== undefined;

// The three role keys for the local demo are issued outside the app, never in the browser bundle.
export function identify(request: Request, channel: Principal["channel"]): Principal | null {
  if (!managed()) return null;
  try {
    const people = z.array(profile).min(1).parse(JSON.parse(process.env.SAFESHIP_MEMBERS!));
    if (
      new Set(people.map((p) => p.id)).size !== people.length ||
      new Set(people.map((p) => p.token)).size !== people.length ||
      !people.some((p) => p.role === "owner")
    )
      return null;
    const person = people.find((p) => request.headers.get("authorization") === "Bearer " + p.token);
    if (!person || (person.role === "owner" && channel !== "console")) return null;
    return { id: person.id, role: person.role, limit: person.limit, channel };
  } catch {
    return null;
  }
}

export type Review = {
  id: string;
  user: string;
  service: string;
  channel: Principal["channel"];
  status: "pending" | "once" | "timed" | "used" | "denied" | "revoked" | "expired";
  expires: number;
  reviewer?: string;
};
export type AccessState = {
  paused: boolean;
  reviews: Review[];
  usage: Map<string, number[]>;
  head: string;
};
export const newAccess = (): AccessState => ({ paused: false, reviews: [], usage: new Map(), head: "0".repeat(64) });
export function usage(state: AccessState, user: string, now = Date.now()) {
  const times = (state.usage.get(user) ?? []).filter((ts) => ts > now - 3600000);
  state.usage.set(user, times);
  return times;
}
export function expire(state: AccessState, now = Date.now()) {
  for (const r of state.reviews)
    if (["pending", "once", "timed"].includes(r.status) && r.expires <= now) r.status = "expired";
}

// Called synchronously after the cage's hard rules and before a protected read or autonomous change.
export function authorize(state: AccessState, who: Principal, tool: string, service: string, now = Date.now()) {
  if (state.paused) return { deny: "project_paused" };
  if (who.role === "owner") return { deny: "review_only" };
  if (tool === "get_status") return {};
  if (who.role === "intern" && tool !== "read_logs") return { deny: "role_restricted" };
  if (["deploy_prod", "rollback_prod", "delete_database"].includes(tool)) return {}; // existing separate owner approval
  const times = usage(state, who.id, now);
  if (times.length >= who.limit) return { deny: "hourly_limit" };
  if (who.role === "intern") {
    expire(state, now);
    const current = state.reviews.find(
      (r) => r.user === who.id && r.service === service && ["pending", "once", "timed"].includes(r.status),
    );
    if (!current) {
      const request: Review = {
        id: randomUUID(),
        user: who.id,
        service,
        channel: who.channel,
        status: "pending",
        expires: now + 300000,
      };
      state.reviews.unshift(request);
      return { wait: request.id };
    }
    if (current.status === "pending") return { wait: current.id };
    if (current.status === "once") current.status = "used";
  }
  times.push(now);
  return {};
}
export function review(state: AccessState, who: Principal, id: string, decision: string, now = Date.now()) {
  expire(state, now);
  const item = state.reviews.find((r) => r.id === id);
  if (!item || who.role !== "owner" || item.user === who.id) return;
  if (decision === "revoke" && (item.status === "once" || item.status === "timed")) item.status = "revoked";
  else if (item.status === "pending" && decision === "deny") item.status = "denied";
  else if (!state.paused && item.status === "pending" && (decision === "once" || decision === "timed")) {
    item.status = decision;
    item.expires = now + 300000;
  } else return;
  item.reviewer = who.id;
  return item;
}

// Hash the immutable decision. E5 annotations arrive asynchronously and are advisory.
function digest(previous: string, row: AuditEntry) {
  const payload = { ...row, intentShadow: undefined, hash: undefined };
  return createHash("sha256").update(previous).update(JSON.stringify(payload)).digest("hex");
}
export function seal(state: AccessState, row: AuditEntry) {
  row.hash = state.head = digest(state.head, row);
}
export function verify(state: AccessState, rows: AuditEntry[]) {
  let head = "0".repeat(64);
  for (const row of rows) {
    head = digest(head, row);
    if (head !== row.hash) return false;
  }
  return head === state.head;
}
