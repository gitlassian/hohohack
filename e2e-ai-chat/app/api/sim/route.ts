import type { ClusterStore } from "@/lib/cluster";
import { CageInputError, snapshot } from "@/lib/cage";
import { post } from "@/lib/route";
import { INCIDENT_TICKS, applyStep, step } from "@/lib/sim";

// POST /api/sim {action: "tick" | "incident"}: demo traffic for the simulated cluster (lib/sim.ts).
// Only the UI's Live switch calls it; e2e runs never do, so tests always see the seed.

type Sim = { tick: number; epoch: number; incidentAt?: number; generated: Set<string> };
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

  if (body.action === "incident") {
    if (sim.incidentAt === undefined || sim.tick - sim.incidentAt > INCIDENT_TICKS) sim.incidentAt = sim.tick;
  } else if (body.action !== "tick") {
    throw new CageInputError("action must be tick or incident");
  }
  const since = sim.incidentAt === undefined ? undefined : sim.tick - sim.incidentAt;
  applyStep(
    cage.store,
    step(1, sim.tick, since !== undefined && since <= INCIDENT_TICKS ? since : undefined),
    sim.generated,
  );
  if (since !== undefined && since >= INCIDENT_TICKS) sim.incidentAt = undefined;
  sim.tick++;
  return snapshot();
});
