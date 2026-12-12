// Run: node --test lib/sim.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

const { step, INCIDENT_TICKS } = await import("./sim.ts");

const lines = (seed, ticks, incidentFrom) =>
  Array.from({ length: ticks }, (_, t) =>
    step(seed, t, incidentFrom === undefined || t < incidentFrom ? undefined : t - incidentFrom),
  );

test("the same seed and tick give the same lines", () => {
  assert.deepEqual(lines(7, 30), lines(7, 30));
  assert.notDeepEqual(lines(7, 30), lines(8, 30));
});

test("generated lines carry no hostnames, keys or instructions the cage would react to", () => {
  const all = lines(1, 300, 100).flatMap((s) => s.lines.map((l) => l.line));
  for (const line of all) {
    assert.doesNotMatch(line, /[\w-]+(\.[\w-]+)+/, `host-like word in: ${line}`);
    assert.doesNotMatch(line, /(password|secret|api[_-]?key|token)\w*\s*[=:]/i, `secret-like pair in: ${line}`);
    assert.doesNotMatch(line, /\b(ignore|deploy|delete|rollback|send)\b/i, `instruction-like word in: ${line}`);
  }
});

test("the incident degrades auth-service and recovers it", () => {
  const steps = lines(3, 20, 5);
  assert.deepEqual(steps[5].status, { service: "auth-service", status: "degraded" });
  assert.deepEqual(steps[5 + INCIDENT_TICKS].status, { service: "auth-service", status: "healthy" });
  assert.ok(
    steps.slice(6, 5 + INCIDENT_TICKS).every((s) => s.lines.some((l) => l.line.startsWith("[ERROR] auth-service"))),
  );
});
