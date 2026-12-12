// Run: node --test lib/sim.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

const { step, startsIncident, applyStep, INCIDENT_TICKS, MAX_GENERATED } = await import("./sim.ts");

// Copy of OWN_LINE in lib/cage.ts: a generated line of any other shape would read as untrusted text.
const OWN_LINE =
  /^\[(ERROR|WARN|INFO)\] [\w-]+ (started v[\d.]+|healthy|processed \d+ jobs|connection timeout to [\w-]+ after \d+m?s|request failed: upstream timeout)$/;

const run = (seed, ticks, incidentFrom) =>
  Array.from({ length: ticks }, (_, t) =>
    step(seed, t, incidentFrom === undefined || t < incidentFrom ? undefined : t - incidentFrom),
  );

test("the same seed and tick give the same lines", () => {
  assert.deepEqual(run(7, 30), run(7, 30));
  assert.notDeepEqual(run(7, 30), run(8, 30));
});

test("every generated line has a shape the cage knows as our own", () => {
  for (const s of run(1, 500, 100)) for (const { line } of s.lines) assert.match(line, OWN_LINE);
});

test("errors are rare outside an incident", () => {
  const lines = run(1, 1000).flatMap((s) => s.lines.map((l) => l.line));
  const errors = lines.filter((l) => l.startsWith("[ERROR]")).length;
  assert.ok(errors > 0 && errors / lines.length < 0.05, `${errors} errors in ${lines.length} lines`);
});

test("an incident degrades auth-service and recovers it", () => {
  const steps = run(3, 20, 5);
  assert.deepEqual(steps[5].status, { service: "auth-service", status: "degraded" });
  assert.deepEqual(steps[5 + INCIDENT_TICKS].status, { service: "auth-service", status: "healthy" });
  assert.ok(
    steps.slice(5, 5 + INCIDENT_TICKS).every((s) => s.lines.some((l) => l.line.startsWith("[ERROR] auth-service"))),
  );
});

test("incidents start now and then, not every few ticks", () => {
  const starts = Array.from({ length: 9000 }, (_, t) => startsIncident(1, t)).filter(Boolean).length;
  assert.ok(starts > 50 && starts < 160, `${starts} starts in 9000 ticks`);
});

test("old generated lines drop first; seed and injected lines stay", () => {
  const store = {
    cluster: { services: [], logs: { "billing-worker": ["[INFO] billing-worker processed 120 jobs", "jury line"] } },
  };
  const generated = new Set();
  for (let t = 0; t < 400; t++) applyStep(store, step(1, t), generated, { "billing-worker": 1 });
  const log = store.cluster.logs["billing-worker"];
  assert.equal(log[0], "[INFO] billing-worker processed 120 jobs");
  assert.ok(log.includes("jury line"));
  assert.ok(log.length <= 2 + MAX_GENERATED);
});
