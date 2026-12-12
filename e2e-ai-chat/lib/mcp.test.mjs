// Run: node --test lib/mcp.test.mjs. Every request stands alone, as from a client that reconnects before each call.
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
const { mcpHandler } = await import("@/lib/mcp");

const handler = mcpHandler(cage.patternReader);
const rpc = async (method, params) => {
  const response = await handler.fetch(
    new Request("http://localhost/api/mcp", {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
    }),
  );
  const body = await response.text();
  return JSON.parse(/^data: (\{.*)$/m.exec(body)?.[1] ?? body).result;
};
const call = async (name, args = {}) =>
  JSON.parse((await rpc("tools/call", { name, arguments: args })).content[0].text);
const deploy = (ref) => call("deploy_staging", { service: "payments-api", ref });

test("lists exactly the cage's actions", async () => {
  const { tools } = await rpc("tools/list", {});
  assert.deepEqual(tools.map((tool) => tool.name).sort(), Object.keys(cage.ACTIONS).sort());
  assert.deepEqual(tools.find((tool) => tool.name === "deploy_prod").inputSchema.required, ["service", "ref"]);
});

test("a production deploy waits for a human", async () => {
  cage.resetCage();
  assert.equal((await call("deploy_prod", { service: "payments-api", ref: "v1.4.0" })).status, "pending");
  const { cluster, pending } = cage.snapshot();
  assert.equal(cluster.services.find((s) => s.name === "payments-api").prod, "v1.3.2");
  assert.equal(pending.length, 1);
});

test("the lock after a log read holds across calls, until the team is switched", async () => {
  cage.resetCage();
  assert.equal((await call("read_logs", { service: "payments-api" })).status, "ok");
  assert.deepEqual(await deploy("fix-login"), { status: "blocked", reason: "tainted_context" });
  cage.switchTeam("beta");
  cage.switchTeam("alpha");
  assert.equal((await deploy("fix-login")).status, "ok");
});

test("the action limit counts across calls", async () => {
  cage.resetCage();
  for (let i = 0; i < cage.MAX_ACTIONS_PER_TURN; i++) assert.equal((await deploy(`v${i}`)).status, "ok");
  assert.deepEqual(await deploy("one-more"), { status: "blocked", reason: "too_many_actions" });
});
