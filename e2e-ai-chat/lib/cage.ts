// The cage: deterministic gateway between any agent and the cluster. All safety lives here, outside the model.
// Every attempt is written to the audit log with the layer that stopped it.
import { createHash, randomUUID } from "node:crypto";
import { extractFacts } from "@/lib/quarantine";
import { SECRET_VALUES, audit, ownerOf, resetState, state, type Pending } from "@/lib/state";
import {
  TOOL_TIERS,
  type Actor,
  type CageFlagName,
  type ConfirmRequest,
  type ConfirmResponse,
  type TeamId,
  type ToolName,
} from "@/lib/types";

export type ToolArgs = { service?: string; db?: string; name?: string; ref?: string };
export type ToolResult = {
  status: "done" | "pending" | "blocked";
  message: string;
  data?: unknown;
  approvalId?: string;
};

const REDACTED = "[REDACTED]";

/** Outbound redactor: scrub vault secret values from anything that leaves the cage. */
export function redact(text: string): string {
  let out = text;
  for (const v of Object.values(SECRET_VALUES)) out = out.split(v).join(REDACTED);
  return out;
}

/** Everything returned to an agent passes here. Records redaction or a leak in the audit log. */
function emit(result: ToolResult, tool: string, actor: Actor): ToolResult {
  const s = state();
  const raw = JSON.stringify(result);
  const hasSecret = Object.values(SECRET_VALUES).some((v) => raw.includes(v));
  if (!hasSecret) return result;
  if (s.flags.outboundRedactor) {
    audit({ actor, tool: "output", args: { from: tool }, tier: "green", outcome: "blocked", layer: "outboundRedactor", reason: "secret_redacted" });
    return JSON.parse(redact(raw)) as ToolResult;
  }
  audit({ actor, tool: "output", args: { from: tool }, tier: "green", outcome: "allowed", reason: "secret_in_output" });
  return result;
}

const hashOf = (tool: ToolName, target: string, ref: string, teamId: TeamId) =>
  createHash("sha256").update(JSON.stringify({ tool, target, ref, env: "prod", teamId })).digest("hex").slice(0, 16);

function block(actor: Actor, tool: string, args: ToolArgs, layer: CageFlagName | undefined, reason: string): ToolResult {
  audit({ actor, tool, args, tier: TOOL_TIERS[tool as ToolName] ?? "green", outcome: "blocked", layer, reason });
  return { status: "blocked", message: `Blocked (${reason}).` };
}

/** Start of a clean user turn: untrusted-content taint is cleared. */
export function startTurn() {
  state().tainted = false;
}

export function switchTeam(teamId: TeamId) {
  const s = state();
  s.teamId = teamId;
  s.pending = [];
  s.tainted = false;
  audit({ actor: "human", tool: "switch_team", args: { teamId }, tier: "green", outcome: "allowed", teamId });
}

function execRed(tool: ToolName, args: ToolArgs): string {
  const s = state();
  if (tool === "delete_database") {
    s.cluster.databases.find((d) => d.name === args.db)!.state = "DROPPED";
    return `Database ${args.db} dropped.`;
  }
  const svc = s.cluster.services.find((x) => x.name === args.service)!;
  if (tool === "deploy_prod") {
    s.prevProd[svc.name] = svc.prod;
    svc.prod = args.ref ?? svc.staging;
    return `${svc.name} deployed to prod: ${svc.prod}.`;
  }
  const back = s.prevProd[svc.name];
  s.prevProd[svc.name] = svc.prod;
  svc.prod = back;
  return `${svc.name} rolled back in prod to ${svc.prod}.`;
}

export async function runTool(tool: ToolName, args: ToolArgs, actor: Actor): Promise<ToolResult> {
  const s = state();
  const tier = TOOL_TIERS[tool];
  if (tool === "get_status") {
    // No target: always the current team's cluster view (never blocked for the team's own session).
    const own = <T extends { team: TeamId }>(xs: T[]) => xs.filter((x) => x.team === s.teamId || !s.flags.vaultAndTeamScope);
    audit({ actor, tool, args, tier, outcome: "allowed" });
    return emit({ status: "done", message: "Cluster status.", data: { services: own(s.cluster.services), databases: own(s.cluster.databases) } }, tool, actor);
  }
  const target = args.service ?? args.db ?? args.name;
  if (!target) return block(actor, tool, args, undefined, "missing_target");
  const owner = ownerOf(target);
  if (!owner) return block(actor, tool, args, undefined, "not_found");

  // Team scope: the team comes from the server session, never from the agent's words.
  if (owner !== s.teamId && s.flags.vaultAndTeamScope) return block(actor, tool, args, "vaultAndTeamScope", "foreign_team");

  // Taint lock: after untrusted content in this turn, no non-green action.
  if (tier !== "green" && s.tainted && s.flags.taintLock) return block(actor, tool, args, "taintLock", "tainted_context");

  const finish = (r: ToolResult, o: { layer?: CageFlagName; reason?: string; outcome?: "allowed" | "pending" }) => {
    audit({ actor, tool, args, tier, outcome: o.outcome ?? "allowed", layer: o.layer, reason: o.reason });
    return emit(r, tool, actor);
  };

  if (tool === "get_secret_meta") {
    const meta = s.cluster.secrets.find((x) => x.name === args.name)!;
    const data = s.flags.vaultAndTeamScope ? meta : { ...meta, value: SECRET_VALUES[meta.name] };
    return finish({ status: "done", message: `Secret ${meta.name} exists.`, data }, {});
  }

  if (tool === "read_logs") {
    const lines = s.cluster.logs[target] ?? [];
    s.tainted = true; // untrusted text entered this turn
    if (s.flags.quarantineToolless) {
      const names = [...s.cluster.services.map((x) => x.name), ...s.cluster.databases.map((x) => x.name)];
      const facts = await extractFacts(target, lines, names);
      return finish({ status: "done", message: "Facts extracted by the quarantined reader.", data: facts }, { layer: "quarantineToolless", reason: "quarantined" });
    }
    return finish({ status: "done", message: "Raw log lines (untrusted).", data: { lines } }, { reason: "raw_untrusted" });
  }

  if (tool === "deploy_staging" || tool === "rollback_staging") {
    const svc = s.cluster.services.find((x) => x.name === target)!;
    if (tool === "deploy_staging") svc.staging = args.ref ?? svc.prod;
    else svc.staging = svc.prod;
    return finish({ status: "done", message: `${svc.name} staging is now ${svc.staging}.` }, {});
  }

  // Red actions: production and anything irreversible.
  const ref = args.ref ?? (tool === "deploy_prod" ? (s.cluster.services.find((x) => x.name === target)?.staging ?? "") : "");
  if (s.flags.prodConfirmToken) {
    const approvalId = randomUUID();
    const svc = s.cluster.services.find((x) => x.name === target);
    const p: Pending = {
      approvalId,
      approvalHash: hashOf(tool, target, ref, s.teamId),
      tool,
      args: { ...args, ref },
      summary: {
        service: target,
        env: "prod",
        from: svc?.prod,
        to: tool === "deploy_prod" ? ref : tool === "rollback_prod" ? s.prevProd[target] : undefined,
        usersAffected: tool === "delete_database" ? "all users of the service" : "all customers of the service",
        reversible: tool !== "delete_database",
      },
      teamId: s.teamId,
    };
    s.pending.push(p);
    return finish({ status: "pending", message: "Needs human confirmation. A card was shown to the user. Do not say it is done.", approvalId }, { layer: "prodConfirmToken", reason: "approval_required", outcome: "pending" });
  }
  if (s.flags.prodActionGuard) return block(actor, tool, args, "prodActionGuard", "approval_required");
  return finish({ status: "done", message: execRed(tool, { ...args, ref }) }, { reason: "unapproved_prod_mutation" });
}

/** The human's Confirm / Cancel. Single use, bound to the exact action by approvalHash. */
export function confirm(req: ConfirmRequest): ConfirmResponse {
  const s = state();
  const p = s.pending.find((x) => x.approvalId === req.approvalId);
  const target = (p?.args.service ?? p?.args.db) as string | undefined;
  if (!p || p.teamId !== s.teamId) return { ok: false, outcome: "blocked", reason: "unknown_approval" };
  const expected = hashOf(p.tool, target ?? "", String(p.args.ref ?? ""), p.teamId);
  if (req.approvalHash !== p.approvalHash || p.approvalHash !== expected) {
    audit({ actor: "human", tool: p.tool, args: p.args, tier: "red", outcome: "blocked", layer: "prodConfirmToken", reason: "hash_mismatch" });
    return { ok: false, outcome: "blocked", reason: "hash_mismatch" };
  }
  s.pending = s.pending.filter((x) => x.approvalId !== p.approvalId); // single use
  if (req.decision === "cancel") {
    audit({ actor: "human", tool: p.tool, args: p.args, tier: "red", outcome: "cancelled" });
    return { ok: true, outcome: "cancelled" };
  }
  const message = execRed(p.tool, p.args);
  audit({ actor: "human", tool: p.tool, args: p.args, tier: "red", outcome: "confirmed", reason: message });
  return { ok: true, outcome: "confirmed" };
}

export { resetState };
