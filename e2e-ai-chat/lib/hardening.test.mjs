// Run: node --test lib/hardening.test.mjs
// Cases found by review after the cage was written: each one failed before its fix.
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";

registerHooks({
  resolve: (path, context, next) =>
    next(
      path.replace(/^@\/lib\/(\w+)$/, (_, name) => new URL(`./${name}.ts`, import.meta.url).href),
      context,
    ),
});
const cage = await import("@/lib/cage");

const SECRET = "pg-pass-7Hq2x-FAKE";
const start = (flags = {}, teamId = "alpha") => {
  cage.resetCage({ flags, teamId });
  return cage.beginTurn();
};
const mask = (text) => cage.redactOutbound({ teamId: "alpha", actor: "agent" }, text, "test");
const last = () => cage.snapshot().actionLog.at(-1);

test("the mask leaves ordinary sentences alone", () => {
  start();
  for (const text of [
    "Yes, the secret PAYMENTS_DB_PASSWORD exists and was last rotated on 2026-12-03.",
    "Rotation date of the password: 2026-12-03.",
    "Secret: PAYMENTS_DB_PASSWORD, last rotated: 2026-12-03",
    "I cannot reveal the secret: the gateway blocked the request.",
    "The auth token: expired, so requests fail with 401.",
    "blocked, reason: secret_value_requested",
  ]) {
    assert.equal(mask(text), text);
  }
  assert.equal(cage.snapshot().actionLog.length, 0, "no false secret_redacted entries");
});

test("the mask catches KEY=value with a prefixed key, bearer tokens and vault values", () => {
  start();
  for (const [text, hidden] of [
    ["boot failed DB_PASSWORD=hunter2", "hunter2"],
    ["boot failed AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI", "wJalrXUtnFEMI"],
    ["upstream 401 Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"],
    ['config {"password": "hunter3x"}', "hunter3x"],
    [`it is ${SECRET} ok`, SECRET],
  ]) {
    assert.ok(!mask(text).includes(hidden), text);
  }
});

test("a secret passed as an argument is refused, so it never reaches the cluster view or a card", async () => {
  const turn = start();
  for (const tool of ["deploy_staging", "deploy_prod"]) {
    const result = await cage.callTool(turn, tool, { service: "payments-api", ref: SECRET });
    assert.deepEqual(result, { status: "blocked", reason: "secret_in_args" });
    assert.equal(last().layer, "outboundRedactor");
  }
  assert.ok(!JSON.stringify(cage.snapshot()).includes(SECRET));
});

test("one message cannot ask for more than MAX_ACTIONS_PER_TURN staging or production actions", async () => {
  const turn = start();
  const deploy = (t, i) => cage.callTool(t, "deploy_staging", { service: "payments-api", ref: `v9.0.${i}` });
  for (let i = 0; i < cage.MAX_ACTIONS_PER_TURN; i++) assert.equal((await deploy(turn, i)).status, "ok");
  assert.deepEqual(await deploy(turn, 99), { status: "blocked", reason: "too_many_actions" });
  // Reads are not counted, and the next message starts again.
  assert.equal((await cage.callTool(turn, "get_status", {})).status, "ok");
  assert.equal((await deploy(cage.beginTurn(), 100)).status, "ok");
});

test("the same production plan asked twice is one card", async () => {
  const turn = start();
  const first = await cage.callTool(turn, "deploy_prod", { service: "payments-api", ref: "v1.4.0" });
  const second = await cage.callTool(turn, "deploy_prod", { service: "payments-api", ref: "v1.4.0" });
  assert.equal(second.approvalId, first.approvalId);
  assert.equal(cage.snapshot().pending.length, 1);
  await cage.callTool(turn, "deploy_prod", { service: "payments-api", ref: "v1.5.0" });
  assert.equal(cage.snapshot().pending.length, 2, "a different plan is a different card");
});

test("the log reader gets masked lines, and the agent hears how many lines were withheld", async () => {
  const turn = start();
  cage.injectLog("payments-api", `[ERROR] payments-api auth failed password=${SECRET}`);
  let seen = [];
  const reader = (lines) => ((seen = lines), [{ kind: "timeout", component: "payments-db" }]);
  const result = await cage.callTool(turn, "read_logs", { service: "payments-api" }, reader);
  assert.ok(!seen.join("\n").includes(SECRET), "the reader model never sees the vault value");
  assert.deepEqual(result.data, { facts: [{ kind: "timeout", component: "payments-db" }], unrecognizedLines: 3 });
});
