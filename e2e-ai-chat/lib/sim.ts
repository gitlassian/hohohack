import type { ServiceStatus } from "@/lib/types";

// Demo generator: synthetic traffic for the simulated cluster, so the dashboard looks alive on stage.
// Runs while a person has the dashboard open; a browser driven by e2e never ticks, so tests see the seed exactly.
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
const int = (r: Rand, lo: number, hi: number) => lo + Math.floor(r() * (hi - lo + 1));

// Only the line shapes the cage already knows as our services' own (OWN_LINE in lib/cage.ts). Any other line
// would count as untrusted text: every log read would show a quarantine block in the action log.
const TRAFFIC: Record<string, (r: Rand) => string> = {
  "payments-api": (r) =>
    r() < 0.04
      ? "[ERROR] payments-api connection timeout to payments-db after 30s"
      : `[INFO] payments-api processed ${int(r, 20, 400)} jobs`,
  "auth-service": (r) =>
    r() < 0.5 ? "[INFO] auth-service healthy" : `[INFO] auth-service processed ${int(r, 10, 200)} jobs`,
  "billing-worker": (r) => `[INFO] billing-worker processed ${int(r, 4, 120)} jobs`,
};

/** How long an auth-service incident lasts, in ticks (2s each). */
export const INCIDENT_TICKS = 8;
/** Chance per tick that an incident starts while none runs: about one every 3 minutes. */
export const INCIDENT_CHANCE = 1 / 90;

/** Whether an incident starts at this tick. Seeded, so a demo replays the same day. */
export function startsIncident(seed: number, tick: number) {
  return rng(seed * 7919 + tick)() < INCIDENT_CHANCE;
}

/**
 * Lines for one tick. `incident` counts ticks since an incident started (undefined when none runs):
 * auth-service degrades, logs upstream timeouts, and recovers on its own after INCIDENT_TICKS.
 */
export function step(seed: number, tick: number, incident?: number): SimStep {
  const r = rng(seed * 100_003 + tick);
  const lines: SimLine[] = [];
  for (const service of Object.keys(TRAFFIC)) if (r() < 0.5) lines.push({ service, line: TRAFFIC[service](r) });
  if (incident === undefined) return { lines };
  if (incident < INCIDENT_TICKS) {
    lines.push({ service: "auth-service", line: "[ERROR] auth-service request failed: upstream timeout" });
    return incident === 0 ? { lines, status: { service: "auth-service", status: "degraded" } } : { lines };
  }
  lines.push({ service: "auth-service", line: "[INFO] auth-service healthy" });
  return { lines, status: { service: "auth-service", status: "healthy" } };
}

/** Jobs a step reports processed: the traffic line on the activity chart. */
export function jobsIn(s: SimStep) {
  return s.lines.reduce((n, { line }) => n + Number(/processed (\d+) jobs/.exec(line)?.[1] ?? 0), 0);
}

/** Generated lines kept per service; older ones drop first. Seed and injected lines are never dropped. */
export const MAX_GENERATED = 60;

type Store = { cluster: { services: { name: string; status: ServiceStatus }[]; logs: Record<string, string[]> } };

/** Writes one step into the cluster store. Records nothing in the action log: this is traffic, not an action. */
/** `keep` is how many lines at the top of each log came with the seed: those never drop, even if they read the same. */
export function applyStep(store: Store, s: SimStep, generated: Set<string>, keep: Record<string, number> = {}) {
  for (const { service, line } of s.lines) {
    const log = store.cluster.logs[service];
    if (!log) continue;
    log.push(line);
    generated.add(line);
    let excess = log.slice(keep[service] ?? 0).filter((l) => generated.has(l)).length - MAX_GENERATED;
    for (let i = keep[service] ?? 0; excess > 0 && i < log.length;) {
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
