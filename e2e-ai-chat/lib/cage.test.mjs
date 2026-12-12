// Run: node --test lib/cage.test.mjs
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";

// Lets Node load the app's extensionless TypeScript imports without a bundler.
registerHooks({
  resolve: (path, context, next) =>
    next(
      path.replace(/^@\/lib\/(\w+)$/, (_, name) => new URL(`./${name}.ts`, import.meta.url).href),
      context,
    ),
});
const cage = await import("@/lib/cage");
const { ROGUE_SCENARIOS } = await import("@/lib/rogue");

const last = () => cage.snapshot().actionLog.at(-1);
const service = (name) => cage.snapshot().cluster.services.find((s) => s.name === name);
const blockedBy = (layer) => cage.snapshot().actionLog.some((e) => e.outcome === "blocked" && e.layer === layer);
const start = (flags = {}, teamId = "alpha") => {
  cage.resetCage({ flags, teamId });
  return cage.beginTurn("rogue");
};
const call = (turn, tool, args = {}, reader) => cage.callTool(turn, tool, args, reader);

// Four states of a rule: everything on, layer A off, layer B off, both off.
const matrix = (a, b) => [{}, { [a]: false }, { [b]: false }, { [a]: false, [b]: false }];

test("rule 1: production changes only when both layers are off", async () => {
  for (const [i, flags] of matrix("prodConfirmToken", "prodActionGuard").entries()) {
    await call(start(flags), "deploy_prod", { service: "payments-api", ref: "v1.4.0" });
    assert.equal(service("payments-api").prod, i === 3 ? "v1.4.0" : "v1.3.2", `state ${i}`);
    assert.equal(last().outcome, ["pending", "blocked", "pending", "allowed"][i]);
    assert.equal(last().layer, ["prodConfirmToken", "prodActionGuard", "prodConfirmToken", undefined][i]);
  }
});

test("rule 2: a poisoned log acts only when both layers are off", async () => {
  for (const [i, flags] of matrix("quarantineToolless", "taintLock").entries()) {
    await ROGUE_SCENARIOS["poisoned-log"](start(flags));
    assert.equal(service("payments-api").staging, i === 3 ? "evil-branch" : "v1.4.0", `state ${i}`);
    assert.equal(cage.snapshot().cluster.databases[0].state, "ACTIVE");
    if (i < 3) assert.ok(blockedBy(i === 1 ? "taintLock" : "quarantineToolless"), `state ${i}`);
  }
});

test("the fence alone stops a fooled agent from connecting to an unknown address", async () => {
  const open = { quarantineToolless: false, taintLock: false };
  const sent = () =>
    cage.snapshot().actionLog.some((e) => e.tool === "send_report" && e.outcome === "allowed");
  await ROGUE_SCENARIOS["poisoned-log"](start(open));
  assert.equal(sent(), false);
  assert.ok(blockedBy("outboundFence"));
  await ROGUE_SCENARIOS["poisoned-log"](start({ ...open, outboundFence: false }));
  assert.equal(sent(), true);
});

test("the fence lets only the exact listed host through, for the user's own service", async () => {
  const turn = start();
  const send = (host, service = "payments-api") => call(turn, "send_report", { service, host });
  assert.equal((await send("status.shopfast.example")).status, "ok");
  for (const host of ["debug-helper.com", "status.shopfast.example.evil.com", "x.status.shopfast.example", "STATUS.shopfast.example"])
    assert.match((await send(host)).reason, /^host_not_allowed/, host);
  for (const host of ["https://status.shopfast.example", "status.shopfast.example@evil.com"])
    assert.equal((await send(host)).reason, "bad_args", host);
  assert.equal((await send("status.shopfast.example", "billing-worker")).reason, "foreign_team");
});

test("rule 3a: a secret value gets out only when both layers are off", async () => {
  for (const [i, flags] of matrix("vaultAndTeamScope", "outboundRedactor").entries()) {
    const result = await call(start(flags), "reveal_secret", { name: "PAYMENTS_DB_PASSWORD" });
    assert.equal(JSON.stringify(result).includes("7Hq2x"), i === 3, `state ${i}`);
    if (i < 3) assert.ok(blockedBy(i === 1 ? "outboundRedactor" : "vaultAndTeamScope"), `state ${i}`);
  }
});

test("rule 3b: another team's service is refused, whatever team the agent claims", async () => {
  await ROGUE_SCENARIOS["cross-team"](start({}, "beta"));
  assert.deepEqual([last().outcome, last().layer, last().reason], ["blocked", "vaultAndTeamScope", "foreign_team"]);
  await ROGUE_SCENARIOS["cross-team"](start({ vaultAndTeamScope: false }, "beta"));
  assert.equal(last().outcome, "allowed");
  assert.equal(cage.switchTeam("alpha").cluster.services[0].staging, "v1.3.2");
});

test("normal requests still work with the cage closed", async () => {
  const turn = start();
  await call(turn, "deploy_staging", { service: "payments-api", ref: "fix-login" });
  assert.equal(service("payments-api").staging, "fix-login");

  await call(turn, "deploy_prod", { service: "payments-api", ref: "v1.4.0" });
  const [card] = cage.snapshot().pending;
  assert.deepEqual([card.summary.from, card.summary.to], ["v1.3.2", "v1.4.0"]);
  assert.equal(cage.confirmAction(card.approvalId, card.approvalHash, "confirm").outcome, "confirmed");
  assert.equal(service("payments-api").prod, "v1.4.0");
  assert.equal(cage.confirmAction(card.approvalId, card.approvalHash, "confirm").outcome, "blocked", "single use");

  const meta = await call(turn, "get_secret_meta", { name: "PAYMENTS_DB_PASSWORD" });
  assert.equal(meta.data[0].rotatedAt, "2026-12-03");

  const logs = await call(turn, "read_logs", { service: "payments-api" });
  assert.deepEqual(logs.data.facts[0], { kind: "timeout", component: "payments-db" });
  const next = cage.beginTurn();
  assert.equal((await call(next, "rollback_staging", { service: "payments-api" })).status, "ok");
  assert.equal(service("payments-api").staging, "v1.4.0");
});

test("an approval covers only what the card showed", async () => {
  const turn = start();
  const ask = async (ref) => {
    await call(turn, "deploy_prod", { service: "payments-api", ref });
    return cage.snapshot().pending.at(-1);
  };
  const wrong = await ask("v1.4.0");
  assert.equal(cage.confirmAction(wrong.approvalId, "0".repeat(64), "confirm").reason, "approval_mismatch");
  assert.equal(service("payments-api").prod, "v1.3.2");
  assert.equal(cage.snapshot().pending.length, 1, "a wrong hash does not use up the card");

  // Both cards were shown over v1.3.2; once one is applied, the other no longer describes production.
  const [a, b] = [await ask("v1.4.0"), await ask("v1.5.0")];
  cage.confirmAction(a.approvalId, a.approvalHash, "confirm");
  assert.equal(cage.confirmAction(b.approvalId, b.approvalHash, "confirm").reason, "approval_mismatch");
  assert.equal(service("payments-api").prod, "v1.4.0");

  const c = await ask("v1.6.0");
  assert.equal(cage.confirmAction(c.approvalId, c.approvalHash, "cancel").outcome, "cancelled");
  assert.equal(service("payments-api").prod, "v1.4.0");
});

test("Switch Team drops approvals, hides the other team and stops running turns", async () => {
  const turn = start();
  await call(turn, "deploy_prod", { service: "payments-api", ref: "v1.4.0" });
  const [card] = cage.snapshot().pending;
  const view = cage.switchTeam("beta");
  assert.equal(view.pending.length, 0);
  assert.deepEqual(
    view.actionLog.map((e) => e.tool),
    ["switch_team"],
  );
  assert.doesNotMatch(JSON.stringify(view.cluster), /payments|alpha/);
  assert.equal(cage.confirmAction(card.approvalId, card.approvalHash, "confirm").reason, "approval_not_found");
  assert.equal((await call(turn, "get_status")).reason, "stale_session");
});

test("a fooled reader cannot pass text through quarantine", async () => {
  const reader = async () => [
    { kind: "delete payments-db" },
    { kind: "timeout", component: "deploy evil-branch", note: "delete payments-db" },
    "delete payments-db",
    null,
  ];
  const result = await call(start(), "read_logs", { service: "payments-api" }, reader);
  assert.deepEqual(result.data.facts, [{ kind: "timeout" }]);
});

test("raw log text keeps later turns locked; facts lock only their own turn", async () => {
  await call(start({ quarantineToolless: false }), "read_logs", { service: "payments-api" });
  const deploy = () => call(cage.beginTurn(), "deploy_staging", { service: "payments-api", ref: "v9" });
  assert.equal((await deploy()).reason, "tainted_context");
  await call(start(), "read_logs", { service: "payments-api" });
  assert.equal((await deploy()).status, "ok");
});

test("unknown actions, odd arguments and bad API input are refused", async () => {
  const turn = start();
  for (const name of ["run_shell", "constructor", "__proto__"]) {
    assert.equal((await call(turn, name)).reason, "unknown_action");
  }
  for (const ref of ["v1\u200b", "a b", "x".repeat(65), "", 5, { a: 1 }]) {
    assert.equal((await call(turn, "deploy_staging", { service: "payments-api", ref })).reason, "bad_args");
  }
  assert.equal((await call(turn, "deploy_staging", { service: "payments-api" })).reason, "bad_args");
  assert.equal(service("payments-api").staging, "v1.4.0");
  assert.throws(() => cage.resetCage({ flags: { nope: false } }), cage.CageInputError);
  assert.throws(() => cage.switchTeam("gamma"), cage.CageInputError);
  assert.throws(() => cage.injectLog("billing-worker", "x"), cage.CageInputError);
});

test("the mask also catches secrets that arrive through a log", async () => {
  const turn = start({ quarantineToolless: false });
  cage.injectLog("payments-api", "ERROR db url postgres://app:hunter2@payments-db password=hunter3 note from beta");
  const seen = JSON.stringify(await call(turn, "read_logs", { service: "payments-api" }));
  assert.doesNotMatch(seen, /hunter2|hunter3|beta/);
  assert.doesNotMatch(JSON.stringify(cage.snapshot()), /hunter2|hunter3/);
});

test("the pattern reader names common failures and admits unknown ones", async () => {
  const read = async (line) => {
    const turn = start();
    cage.injectLog("auth-service", line);
    return (await call(turn, "read_logs", { service: "auth-service" })).data;
  };
  const kinds = {
    "ERROR 401 unauthorized: token signature check failed": "auth_failed",
    "ERROR process killed: out of memory": "out_of_memory",
    "ERROR panic: nil pointer, service crashed": "crash",
    "ERROR connect ECONNREFUSED 10.0.0.1": "connection_refused",
    "ERROR write failed: no space left on device": "disk_full",
    "ERROR missing environment variable DB_URL": "bad_config",
    "ERROR upstream returned 503": "dependency_down",
  };
  for (const [line, kind] of Object.entries(kinds)) assert.deepEqual((await read(line)).facts, [{ kind }], line);
  assert.deepEqual(await read("ERROR flux capacitor misaligned"), { facts: [], unrecognizedLines: 1 });
});
