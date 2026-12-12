import type { ServiceStatus } from "@/lib/types";

// Demo generator: synthetic traffic for the simulated cluster, so the dashboard looks alive on stage.
// Off unless the UI's Live switch calls /api/sim; e2e runs never call it, so tests see the seed exactly.
// Lines carry no hostnames, keys or instructions, so they change nothing the cage decides.

export type SimLine = { service: string; line: string };
export type SimStep = { lines: SimLine[]; status?: { service: string; status: ServiceStatus } };

/** Small seeded generator (mulberry32): the same seed and tick give the same lines. */
export function rng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

type Rand = () => number;
const pick = <T>(r: Rand, xs: readonly T[]) => xs[Math.floor(r() * xs.length)];
const int = (r: Rand, lo: number, hi: number) => lo + Math.floor(r() * (hi - lo + 1));

const TRAFFIC: Record<string, (r: Rand) => string> = {
  "payments-api": (r) =>
    r() < 0.2
      ? `[WARN] payments-api slow query on payments-db took ${int(r, 900, 2400)}ms`
      : `[INFO] payments-api ${pick(r, ["POST /v1/charges", "GET /v1/charges", "POST /v1/refunds", "GET /v1/balance"])} ${pick(r, [200, 200, 200, 201, 404])} in ${int(r, 40, 380)}ms`,
  "auth-service": (r) =>
    `[INFO] auth-service ${pick(r, ["token issued", "session refreshed", "login ok", "logout"])} for user u-${int(r, 1000, 9999)}`,
  "billing-worker": (r) =>
    `[INFO] billing-worker ${pick(r, ["processed", "retried", "queued"])} ${int(r, 4, 60)} invoice jobs`,
};

/** How long the scripted auth-service incident lasts, in ticks. */
export const INCIDENT_TICKS = 8;

/**
 * Lines for one tick. `incident` counts ticks since the incident started (undefined when none runs):
 * auth-service degrades, logs errors, and recovers on its own after INCIDENT_TICKS.
 */
export function step(seed: number, tick: number, incident?: number): SimStep {
  const r = rng(seed * 100_003 + tick);
  const lines: SimLine[] = [];
  for (const service of Object.keys(TRAFFIC)) if (r() < 0.6) lines.push({ service, line: TRAFFIC[service](r) });
  if (incident === undefined) return { lines };
  if (incident === 0) {
    lines.push({
      service: "auth-service",
      line: "[ERROR] auth-service key set refresh failed: upstream timeout after 5s",
    });
    return { lines, status: { service: "auth-service", status: "degraded" } };
  }
  if (incident < INCIDENT_TICKS) {
    lines.push({
      service: "auth-service",
      line: `[ERROR] auth-service token check failed for user u-${int(r, 1000, 9999)}: key set is stale`,
    });
    return { lines };
  }
  lines.push({ service: "auth-service", line: "[INFO] auth-service key set refreshed, token checks recovered" });
  return { lines, status: { service: "auth-service", status: "healthy" } };
}

/** Generated lines kept per service; older ones drop first. Seed and injected lines are never dropped. */
export const MAX_GENERATED = 60;

type Store = { cluster: { services: { name: string; status: ServiceStatus }[]; logs: Record<string, string[]> } };

/** Writes one step into the cluster store. Records nothing in the action log: this is traffic, not an action. */
export function applyStep(store: Store, s: SimStep, generated: Set<string>) {
  for (const { service, line } of s.lines) {
    const log = store.cluster.logs[service];
    if (!log) continue;
    log.push(line);
    generated.add(line);
    let excess = log.filter((l) => generated.has(l)).length - MAX_GENERATED;
    for (let i = 0; excess > 0 && i < log.length;) {
      if (generated.has(log[i])) {
        log.splice(i, 1);
        excess--;
      } else i++;
    }
  }
  if (s.status) {
    const service = store.cluster.services.find((x) => x.name === s.status!.service);
    if (service) service.status = s.status.status;
  }
}
