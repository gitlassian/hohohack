import { connection } from "next/server";

import { type ClusterStore, seedCluster } from "@/lib/cluster";
import { CageInputError, snapshot } from "@/lib/cage";
import { post } from "@/lib/route";
import { INCIDENT_TICKS, applyStep, jobsIn, startsIncident, step } from "@/lib/sim";

// POST /api/sim {action: "tick"}: demo traffic for the simulated cluster (lib/sim.ts).
// The dashboard calls it every 2s while a person has it open; a browser driven by e2e does not.

const SEED = 1;
/** Seed lines per service: these stay at the top of each log. */
const KEEP = Object.fromEntries(
  Object.entries(seedCluster().cluster.logs).map(([name, lines]) => [name, lines.length]),
);

type Sim = { tick: number; epoch: number; incidentAt?: number; generated: Set<string> };

/** Jobs our services processed, per minute (epoch minute -> count). Survives resets: it is traffic history. */
const traffic = ((globalThis as { __safeshipTraffic?: Map<number, number> }).__safeshipTraffic ??= backfill());

/** The cluster was busy before the server started: the past 14 minutes, from the same seeded generator. */
function backfill() {
  const now = Math.floor(Date.now() / 60_000);
  const ticksPerMinute = 60_000 / 2000;
  return new Map(
    Array.from({ length: 14 }, (_, i) => {
      const minute = now - 14 + i;
      let jobs = 0;
      for (let t = 0; t < ticksPerMinute; t++) jobs += jobsIn(step(SEED, -(minute * ticksPerMinute + t)));
      return [minute, jobs] as const;
    }),
  );
}
const holder = globalThis as typeof globalThis & {
  __safeshipCage?: { store: ClusterStore; epoch: number };
  __safeshipSim?: Sim;
};

export const POST = post((body) => {
  snapshot(); // makes sure the cage state exists
  const cage = holder.__safeshipCage!;
  let sim = (holder.__safeshipSim ??= { tick: 0, epoch: cage.epoch, generated: new Set() });
  // A reset or team switch starts a fresh cluster: drop the old incident and line marks.
  if (sim.epoch !== cage.epoch)
    sim = holder.__safeshipSim = { tick: sim.tick, epoch: cage.epoch, generated: new Set() };

  if (body.action !== "tick") throw new CageInputError("action must be tick");
  if (sim.incidentAt === undefined && startsIncident(SEED, sim.tick)) sim.incidentAt = sim.tick;
  const since = sim.incidentAt === undefined ? undefined : sim.tick - sim.incidentAt;
  const next = step(SEED, sim.tick, since !== undefined && since <= INCIDENT_TICKS ? since : undefined);
  const minute = Math.floor(Date.now() / 60_000);
  traffic.set(minute, (traffic.get(minute) ?? 0) + jobsIn(next));
  for (const m of traffic.keys()) if (m < minute - 15) traffic.delete(m);
  applyStep(cage.store, next, sim.generated, KEEP);
  if (since !== undefined && since >= INCIDENT_TICKS) sim.incidentAt = undefined;
  sim.tick++;
  return snapshot();
});

/** GET /api/sim: jobs per minute over the last 15 minutes, for the activity chart. */
export async function GET() {
  await connection();
  return Response.json({ traffic: Object.fromEntries(traffic) });
}
