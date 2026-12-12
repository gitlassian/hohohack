import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";

registerHooks({
  resolve: (path, ctx, next) =>
    next(
      path.replace(/^@\/lib\/(\w+)$/, (_, name) => new URL("./" + name + ".ts", import.meta.url).href),
      ctx,
    ),
});
const cage = await import("@/lib/cage");
const { authorize, review, newAccess, verify, seal, identify } = await import("@/lib/access");
const route = await import("../app/api/access/route.ts");
const { mcpHandler } = await import("@/lib/mcp");
const staff = { id: "Alex", role: "intern", limit: 2, channel: "console" };
const owner = { id: "Sam", role: "owner", limit: 1, channel: "console" };
const dev = { id: "Mia", role: "developer", limit: 2, channel: "chat" };
const service = "payments-api";
const members = [staff, owner, dev].map((p, i) => ({ ...p, token: String(i).repeat(40) }));
process.env.SAFESHIP_MEMBERS = JSON.stringify(members);
const request = (idx, body) =>
  new Request("http://localhost/api/access", {
    method: body ? "POST" : "GET",
    headers: { authorization: "Bearer " + members[idx]?.token },
    body: body ? JSON.stringify(body) : undefined,
  });
const read = (who) => cage.callTool(cage.beginTurn("agent", who), "read_logs", { service });
test("roles come from server profiles and the owner key is console-only", async () => {
  assert.equal(identify(request(9), "console"), null);
  assert.equal(identify(request(1), "mcp"), null);
  assert.equal(identify(request(1), "chat"), null);
  assert.equal((await route.GET(request(9))).status, 401);
  assert.equal((await route.POST(request(0, { action: "pause", role: "owner" }))).status, 403);
  assert.equal((await route.GET(request(0))).status, 200);
});
test("queue deduplicates reads, scopes by service and consumes once across tabs", async () => {
  cage.resetCage();
  const first = await read(staff);
  assert.equal(first.status, "pending");
  assert.equal((await read(staff)).approvalId, first.approvalId);
  assert.equal(cage.accessView(dev).requests.length, 0);
  const id = first.approvalId;
  assert.equal((await route.POST(request(0, { id, action: "once" }))).status, 403);
  assert.equal((await route.POST(request(1, { id, action: "once" }))).status, 200);
  assert.equal((await route.POST(request(1, { id, action: "once" }))).status, 409);
  assert.equal(
    (await cage.callTool(cage.beginTurn("agent", staff), "read_logs", { service: "auth-service" })).status,
    "pending",
  );
  const pair = await Promise.all([read(staff), read(staff)]);
  assert.deepEqual(
    pair.map((p) => p.status),
    ["ok", "pending"],
  );
  assert.equal(cage.accessView(owner).integrity.valid, true);
  assert.equal(cage.accessView(staff).used, 1);
});
test("time-bound review, revoke, expiration and an exact rolling hour", () => {
  const s = newAccess(),
    ask = (at) => authorize(s, staff, "read_logs", service, at);
  const id = ask(0).wait;
  assert.equal(review(s, staff, id, "timed", 1), undefined);
  assert.ok(review(s, owner, id, "timed", 1));
  assert.deepEqual(ask(2), {});
  assert.ok(review(s, owner, id, "revoke", 3));
  const next = ask(4).wait;
  assert.ok(review(s, owner, next, "timed", 5));
  assert.ok(ask(300005).wait);
  assert.equal(review(s, owner, ask(300005).wait, "once", 600005), undefined);
  const renewed = ask(600006).wait;
  assert.ok(review(s, owner, renewed, "once", 600007));
  assert.deepEqual(ask(600008), {});
  assert.equal(ask(3600001).deny, "hourly_limit");
  assert.ok(ask(3600002).wait);
});
test("MCP and chat share usage, identities have separate limits", async () => {
  cage.resetCage();
  const handler = mcpHandler(cage.patternReader, { ...dev, channel: "mcp" });
  const response = await handler.fetch(
    new Request("http://localhost/api/mcp", {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "tools/call",
        params: { name: "read_logs", arguments: { service } },
      }),
    }),
  );
  assert.equal(response.status, 200);
  await response.text();
  assert.equal(cage.accessView(dev).used, 1);
  assert.equal((await read(dev)).status, "ok");
  assert.equal((await read(dev)).reason, "hourly_limit");
  assert.equal(cage.accessView(staff).used, 0);
  assert.equal((await read(staff)).status, "pending");
});
test("pause and owner-only production review preserve the existing cage", async () => {
  cage.resetCage();
  const deploy = (who) => cage.callTool(cage.beginTurn("agent", who), "deploy_prod", { service, ref: "v2" });
  assert.equal((await deploy(staff)).reason, "role_restricted");
  assert.equal((await deploy(dev)).status, "pending");
  assert.equal(cage.accessView(staff).pending.length, 0);
  const [p] = cage.accessView(owner).pending;
  assert.equal(p.requester, dev.id);
  const confirm = (who) => cage.confirmAction(p.approvalId, p.approvalHash, "confirm", who);
  assert.equal(confirm(dev).ok, false);
  assert.equal(cage.manageAccess(owner, "pause"), true);
  assert.equal((await read(dev)).reason, "project_paused");
  assert.equal(confirm(owner).ok, false);
  assert.equal(cage.manageAccess(owner, "resume"), true);
  assert.equal(confirm(owner).ok, true);
  assert.equal(cage.accessView(dev).events[0].outcome, "confirmed");
  assert.equal(
    cage.accessView(staff).events.some((e) => e.outcome === "confirmed"),
    false,
  );
  assert.equal(confirm(owner).ok, false);
  assert.equal(cage.accessView(owner).integrity.valid, true);
});
test("chain verifies decisions independently of late classifier results", () => {
  const s = newAccess(),
    rows = [
      { id: 1, tool: "read_logs", outcome: "pending" },
      { id: 2, tool: "log_access", outcome: "confirmed" },
    ];
  for (const row of rows) seal(s, row);
  rows[0].intentShadow = { status: "unavailable" };
  assert.ok(verify(s, rows));
  assert.ok(!verify(s, rows.slice(0, 1)));
  rows[0].outcome = "allowed";
  assert.ok(!verify(s, rows));
});
