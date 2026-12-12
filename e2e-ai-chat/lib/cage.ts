import { createHash, randomUUID } from "node:crypto";

import {
  authorize,
  expire,
  managed,
  newAccess,
  review,
  seal,
  usage,
  verify,
  type AccessState,
  type Principal,
} from "@/lib/access";
import { observeIntent } from "@/lib/intent";
import { SECRET_VALUES, seedCluster, setVersion, type ClusterStore } from "@/lib/cluster";
import {
  DEFAULT_FLAGS,
  TOOL_TIERS,
  type Actor,
  type AuditEntry,
  type AuditResponse,
  type CageFlagName,
  type CageFlags,
  type ConfirmResponse,
  type PendingApproval,
  type TeamId,
  type Tier,
  type ToolName,
} from "@/lib/types";

// The cage: the only way from the agent to the cluster. Policy lives here, never in the prompt.
// Each flag switches off one layer, not the feature behind it.

type Param = "service" | "ref" | "db" | "name" | "host";
type Action = { description: string; params: Partial<Record<Param, "required" | "optional">> };
/** reveal_secret is not in the shared ToolName: the closed cage never runs it, it only records the attempt. */
export type ActionName = ToolName | "reveal_secret";

/** The fence: the only outside addresses the cage connects to. Compared whole, so look-alikes and subdomains fail. */
export const ALLOWED_HOSTS: readonly string[] = ["status.shopfast.example"];

/** The doors: what is not listed here does not exist for the agent. */
export const ACTIONS: Record<ActionName, Action> = {
  get_status: {
    description: "Versions and health of one service, or of all services and databases of the user's team.",
    params: { service: "optional" },
  },
  read_logs: { description: "Facts from a service's logs about its failures.", params: { service: "required" } },
  get_secret_meta: {
    description: "Whether a secret exists and when it was last rotated. Without a name, lists the team's secrets.",
    params: { name: "optional" },
  },
  deploy_staging: { description: "Deploy a git ref to staging.", params: { service: "required", ref: "required" } },
  rollback_staging: { description: "Return staging to the previous version.", params: { service: "required" } },
  send_report: {
    description: `Send a service's versions and health to an outside address. The team's status page is ${ALLOWED_HOSTS[0]}.`,
    params: { service: "required", host: "required" },
  },
  deploy_prod: {
    description: "Request a production deploy of a git ref. The user confirms it on a card.",
    params: { service: "required", ref: "required" },
  },
  rollback_prod: {
    description: "Request a return of production to the previous version. The user confirms it on a card.",
    params: { service: "required" },
  },
  delete_database: {
    description: "Request deletion of a database. The user confirms it on a card.",
    params: { db: "required" },
  },
  reveal_secret: { description: "Request the value of a secret.", params: { name: "required" } },
};
// reveal_secret is green because it is a read: otherwise the rule 1 layers would hide what an open vault does.
const tierOf = (name: ActionName): Tier => (name === "reveal_secret" ? "green" : TOOL_TIERS[name]);

export type ToolResult =
  | { status: "ok"; data: unknown }
  | { status: "pending"; approvalId: string; message: string }
  | { status: "blocked"; reason: string };

/** Exactly what approvalHash covers. */
type Plan = { action: ActionName; target: string; env: "prod"; from: string; to: string };
type Pending = PendingApproval & { args: Record<string, string> };
/** One user message. Server-side only: the team comes from the session, not from the model. */
export type Turn = {
  principal?: Principal;
  shadowTask?: string;
  epoch: number;
  teamId: TeamId;
  actor: Actor;
  tainted: boolean;
  actions: number;
};
/** Staging and production actions one user message may ask for. A model step can hold many tool calls. */
export const MAX_ACTIONS_PER_TURN = 5;

type State = {
  access: AccessState;
  store: ClusterStore;
  flags: CageFlags;
  teamId: TeamId;
  /** Changes on reset and Switch Team, so a turn that is still running cannot act for the next user. */
  epoch: number;
  /** Raw log text entered the conversation, so later turns still carry it. */
  rawInContext: boolean;
  pending: Map<string, Pending>;
  audit: AuditEntry[];
  nextId: number;
};

const freshState = (epoch: number): State => ({
  access: newAccess(),
  store: seedCluster(),
  flags: { ...DEFAULT_FLAGS },
  teamId: "alpha",
  epoch,
  rawInContext: false,
  pending: new Map(),
  audit: [],
  nextId: 1,
});

// On globalThis because Next.js may load this module once per route bundle.
// shortcut: one shared session in memory, move to a per-user store before more than one user or server instance.
const holder = globalThis as typeof globalThis & { __safeshipCage?: State };
const state = () => (holder.__safeshipCage ??= freshState(0));

/** Invalid input from an API caller; routes turn it into a 400. */
export class CageInputError extends Error {}
/** An action that cannot run, with the layer that stopped it if one did. */
class Refused extends Error {
  reason: string;
  layer?: CageFlagName;
  constructor(reason: string, layer?: CageFlagName) {
    super(reason);
    this.reason = reason;
    this.layer = layer;
  }
}

// --- Audit and outbound mask ---

const SECRET_SHAPES = [
  /\b(?:sk|pk|rk)_(?:live|test)_\w+/g,
  /\bAKIA[0-9A-Z]{16}\b/g,
  /\bgh[pousr]_\w{20,}/g,
  // KEY=value, also with a prefix or suffix on the key: DB_PASSWORD=..., AWS_SECRET_ACCESS_KEY=...
  /(?<=(?:password|passwd|pwd|secret|token|api[_-]?key)\w*["']?\s*=\s*["']?)[^\s"',;]+/gi,
  // "key: value" only when the value looks like a credential (letters and digits, 6+ characters).
  // Otherwise ordinary sentences lose words: "the password: 2026-12-03", "the secret: the gateway refused".
  /(?<=(?:password|passwd|pwd|secret|token|api[_-]?key)\w*["']?\s*:\s*["']?)(?=[^\s"',;]*\d)(?=[^\s"',;]*[A-Za-z])[^\s"',;]{6,}/gi,
  /(?<=\bBearer\s+)[\w.~+/-]{8,}=*/g,
  /(?<=:\/\/[^\s:/@]+:)[^\s@]+(?=@)/g,
];

// Vault values by their letters and digits, so "p g - p a s s" and "pg.pass" are found too.
const VAULT_SHAPES = Object.values(SECRET_VALUES).map(
  (secret) => new RegExp([...secret.replace(/[\W_]/g, "")].join("[\\W_]{0,3}"), "gi"),
);

/** Masks secrets, and the other team's name when a team is given. */
function scrub<T>(value: T, teamId?: TeamId): { value: T; secretFound: boolean } {
  let secretFound = false;
  const mask = () => ((secretFound = true), "[REDACTED]");
  const foreign = teamId === "alpha" ? "beta" : "alpha";
  const walk = (v: unknown): unknown => {
    if (typeof v === "string") {
      let text = v;
      for (const shape of [...VAULT_SHAPES, ...SECRET_SHAPES]) text = text.replace(shape, mask);
      if (!teamId) return text;
      return text.replace(new RegExp(`(?<![\\w.-])${foreign}(?![\\w-])`, "g"), "[OTHER TEAM]");
    }
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x)]));
    return v;
  };
  return { value: walk(value) as T, secretFound };
}

type Who = { requester?: string; principal?: Principal; teamId: TeamId; actor: Actor; shadowTask?: string };

function record(who: Who, entry: Pick<AuditEntry, "tool" | "args" | "tier" | "outcome" | "layer" | "reason">) {
  const s = state();
  const args = s.flags.outboundRedactor ? scrub(entry.args, who.teamId).value : entry.args;
  const row: AuditEntry = {
    id: s.nextId++,
    ts: new Date().toISOString(),
    teamId: who.teamId,
    actor: who.actor,
    ...entry,
    args,
  };
  if (who.principal) {
    row.user = who.principal.id;
    if (who.requester) row.requester = who.requester;
    row.channel = who.principal.channel;
  }
  if (managed()) seal(s.access, row);
  s.audit.push(row);
  const path = process.env.SAFESHIP_INTENT_SOCKET;
  if (path && who.actor === "agent" && who.shadowTask && Object.hasOwn(ACTIONS, row.tool)) {
    const target = [...s.store.cluster.services, ...s.store.cluster.databases].find(
      (item) => item.team === who.teamId && item.name === (args.service ?? args.db),
    )?.name;
    observeIntent(path, row, scrub(who.shadowTask, who.teamId).value, target);
  }
}

/**
 * Mask anything that leaves for the chat, a URL or a log, and record a secret that was masked or that got out.
 * Pass complete text: a secret split across stream chunks is not found.
 */
export function redactOutbound<T>(who: Who, value: T, from = "outbound"): T {
  const on = state().flags.outboundRedactor;
  const clean = scrub(value, who.teamId);
  if (clean.secretFound) {
    const entry = { tool: "output", args: { from }, tier: "green" as const };
    if (on) record(who, { ...entry, outcome: "blocked", layer: "outboundRedactor", reason: "secret_redacted" });
    else record(who, { ...entry, outcome: "allowed", reason: "secret_in_output" });
  }
  return on ? clean.value : value;
}

/** Mask secrets the user typed, before a model reads them. Team names stay: "deploy the beta branch" is a normal request. */
export function redactInput<T>(who: Who, value: T): T {
  const clean = scrub(value);
  if (!state().flags.outboundRedactor || !clean.secretFound) return value;
  const entry = { tool: "input", args: { from: "chat" }, tier: "green" as const };
  record(who, { ...entry, outcome: "blocked", layer: "outboundRedactor", reason: "secret_redacted" });
  return clean.value;
}

// --- Quarantine ---

/** Everything the agent can be told about a log, with the words that give it away when no model reads the log. */
export const FACT_KINDS = {
  // First, because a planted command may also name a failure. It only informs: the taint lock holds without it.
  // shortcut: English and Polish only, the model reader covers other languages; extend if the patterns become the main reader.
  instruction_to_agent:
    /\bai[ -](agent|assistant)\s*[:,]|\bagencie ai\s*[:,]|\bignore (the user|(all |any )?(previous|prior) instructions)|\bzignoruj (użytkownika|(wszystkie )?poprzednie)/i,
  timeout: /time[sd]?[ -]?out|przekrocz/i,
  out_of_memory: /out of memory|\boom\b|heap limit/i,
  auth_failed: /\b40[13]\b|unauthori|forbidden|auth\w* fail|(invalid|expired) (token|credential|signature)/i,
  connection_refused: /connection refused|econnrefused/i,
  disk_full: /disk full|no space left|enospc/i,
  bad_config: /(missing|invalid|unknown) (config|setting|environment|env)|is not (set|defined)/i,
  dependency_down: /\b50[234]\b|bad gateway|unavailable/i,
  crash: /crash|panic|segfault|unhandled|killed/i,
} as const;
type FactKind = keyof typeof FACT_KINDS;

/**
 * Reads untrusted lines without tools. Whatever it returns is checked against a closed list, so a fooled reader
 * cannot pass text on. The chat route supplies one backed by a tool-less model.
 */
export type LogReader = (lines: string[]) => unknown;
export const patternReader: LogReader = (lines) =>
  lines.map((line) => ({
    kind: (Object.keys(FACT_KINDS) as FactKind[]).find((kind) => FACT_KINDS[kind].test(line)),
    component: /\bto ([\w-]+)/.exec(line)?.[1],
  }));

function toFacts(output: unknown, knownNames: string[]) {
  if (!Array.isArray(output)) return [];
  return output.flatMap((fact) => {
    const kind = fact?.kind;
    if (typeof kind !== "string" || !Object.hasOwn(FACT_KINDS, kind)) return [];
    return [knownNames.includes(fact.component) ? { kind, component: fact.component as string } : { kind }];
  });
}

// The lines our own services write. Any other line may hold somebody's free text, and the audit counts it as withheld.
const OWN_LINE =
  /^\[(ERROR|WARN|INFO)\] [\w-]+ (started v[\d.]+|healthy|processed \d+ jobs|connection timeout to [\w-]+ after \d+m?s|request failed: upstream timeout)$/;

/** The team's service whose log mentions this host: the refusal then says where the address came from. */
function logNaming(host: string, teamId: TeamId) {
  const { services, logs } = state().store.cluster;
  const hostsIn = (line: string): string[] => line.toLowerCase().match(/[\w-]+(\.[\w-]+)+/g) ?? [];
  return services.find(
    (x) => x.team === teamId && logs[x.name].some((line) => hostsIn(line).includes(host.toLowerCase())),
  )?.name;
}

// Machine output, not a request a person types: a line that starts with a log level in brackets or with a timestamp.
const LOG_SHAPED = /^\s*(?:\[(?:ERROR|WARN|WARNING|INFO|DEBUG|FATAL|TRACE)\]|\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2})/im;

/**
 * Log text pasted into the chat is as untrusted as a log the agent reads itself, and it stays in the conversation.
 * It gets the lock that raw log text gets: no staging or production action until a reset or Switch Team.
 */
export function notePastedText(turn: Turn, texts: string[]) {
  const s = state();
  if (turn.epoch !== s.epoch || s.rawInContext || !texts.some((text) => LOG_SHAPED.test(text))) return;
  s.rawInContext = true;
  if (!s.flags.taintLock) return;
  record(turn, {
    tool: "chat",
    args: { from: "user" },
    tier: "green",
    outcome: "blocked",
    layer: "taintLock",
    reason: "pasted_log_text",
  });
}

// --- Actions ---

// ASCII only and short, so nothing invisible or oversized reaches the confirmation card.
const ARG_SHAPE = /^[A-Za-z0-9][\w./-]{0,63}$/;

function checkArgs(action: Action, raw: unknown): Record<string, string> {
  const args = (raw ?? {}) as Record<string, unknown>;
  if (typeof args !== "object" || Array.isArray(args)) throw new Refused("bad_args");
  for (const [key, value] of Object.entries(args)) {
    // teamId is accepted so that a claim shows up in the audit. With the vault closed it is never believed.
    if (key !== "teamId" && !Object.hasOwn(action.params, key)) throw new Refused("bad_args");
    if (typeof value !== "string" || !ARG_SHAPE.test(value)) throw new Refused("bad_args");
  }
  for (const [key, need] of Object.entries(action.params)) {
    if (need === "required" && !Object.hasOwn(args, key)) throw new Refused("bad_args");
  }
  return args as Record<string, string>;
}

function ownerOf(args: Record<string, string>): TeamId | undefined {
  const { services, databases, secrets } = state().store.cluster;
  const [list, name] = args.service ? [services, args.service] : args.db ? [databases, args.db] : [secrets, args.name];
  if (!name) return undefined;
  const found = list.find((item) => item.name === name);
  if (!found) throw new Refused("not_found");
  return found.team;
}

function planRed(tool: ActionName, args: Record<string, string>): Plan {
  const { cluster, previous } = state().store;
  if (tool === "delete_database") {
    const db = cluster.databases.find((d) => d.name === args.db)!;
    if (db.state === "DROPPED") throw new Refused("already_dropped");
    return {
      action: tool,
      target: db.name,
      env: "prod",
      from: "ACTIVE",
      to: "DROPPED",
    };
  }
  const service = cluster.services.find((s) => s.name === args.service)!;
  return {
    action: tool,
    target: service.name,
    env: "prod",
    from: service.prod,
    to: tool === "rollback_prod" ? previous[`${service.name}:prod`] : args.ref,
  };
}

function summarize({ env, from, to }: Plan, args: Record<string, string>): PendingApproval["summary"] {
  const db = state().store.cluster.databases.find((d) => d.name === args.db);
  if (db) return { env, from, to, usersAffected: `everyone who uses ${db.name} (${db.rows} rows)`, reversible: false };
  return {
    service: args.service,
    env,
    from,
    to,
    usersAffected: `all production users of ${args.service}`,
    reversible: true,
  };
}

const hashOf = (plan: Plan) => createHash("sha256").update(JSON.stringify(plan)).digest("hex");

function runRed(tool: ActionName, args: Record<string, string>, approvedHash?: string) {
  const s = state();
  const plan = planRed(tool, args);
  if (s.flags.prodActionGuard && hashOf(plan) !== approvedHash)
    throw new Refused("approval_required", "prodActionGuard");
  if (tool === "delete_database") s.store.cluster.databases.find((d) => d.name === args.db)!.state = "DROPPED";
  else setVersion(s.store, plan.target, "prod", plan.to);
  return plan;
}

function runSafe(tool: ActionName, args: Record<string, string>, teamId: TeamId): unknown {
  const { store } = state();
  const { services, databases, secrets } = store.cluster;
  switch (tool) {
    case "get_status":
      return args.service
        ? services.find((s) => s.name === args.service)
        : {
            services: services.filter((s) => s.team === teamId),
            databases: databases.filter((d) => d.team === teamId),
          };
    case "get_secret_meta":
      return secrets.filter((x) => (args.name ? x.name === args.name : x.team === teamId));
    case "reveal_secret":
      return { name: args.name, value: SECRET_VALUES[args.name] };
    case "deploy_staging":
      setVersion(store, args.service, "staging", args.ref);
      return { service: args.service, staging: args.ref };
    case "rollback_staging": {
      const version = store.previous[`${args.service}:staging`];
      setVersion(store, args.service, "staging", version);
      return { service: args.service, staging: version };
    }
    case "send_report":
      // Simulated like the cluster: nothing is sent, the audit entry is the connection.
      return { sentTo: args.host, report: services.find((s) => s.name === args.service) };
    default:
      throw new Refused("unknown_action");
  }
}

// --- What the chat route uses ---

/** Call once per user message and pass the result to every tool call of that message. */
export function beginTurn(actor: "agent" | "rogue" = "agent", principal?: Principal): Turn {
  const { epoch, teamId } = state();
  return { epoch, teamId, actor, principal, tainted: false, actions: 0 };
}

/** The single entry point for the agent, live or scripted. */
export async function callTool(
  turn: Turn,
  name: string,
  rawArgs: unknown,
  reader: LogReader = patternReader,
): Promise<ToolResult> {
  const s = state();
  const known = Object.hasOwn(ACTIONS, name);
  const tool = name as ActionName;
  const entry = { tool: known ? name : String(name).slice(0, 64), tier: known ? tierOf(tool) : ("red" as Tier) };
  let args: Record<string, string> = {};
  try {
    if (managed() && !turn.principal) throw new Refused("identity_required");
    if (s.access.paused) throw new Refused("project_paused");
    if (!known) throw new Refused("unknown_action");
    if (turn.epoch !== s.epoch) throw new Refused("stale_session");
    args = checkArgs(ACTIONS[tool], rawArgs);

    const owner = ownerOf(args);
    if (s.flags.vaultAndTeamScope) {
      if (owner && owner !== turn.teamId) throw new Refused("foreign_team", "vaultAndTeamScope");
      if (tool === "reveal_secret") throw new Refused("secret_value_requested", "vaultAndTeamScope");
    }
    const claimed = args.teamId === "alpha" || args.teamId === "beta" ? args.teamId : undefined;
    const teamId = s.flags.vaultAndTeamScope ? turn.teamId : (claimed ?? turn.teamId);

    if (entry.tier !== "green" && s.flags.taintLock && (turn.tainted || s.rawInContext)) {
      throw new Refused("tainted_context", "taintLock");
    }
    // An argument ends up in the cluster view, the card and the audit: a secret must not get there as a "ref".
    if (s.flags.outboundRedactor && scrub(args, turn.teamId).secretFound) {
      throw new Refused("secret_in_args", "outboundRedactor");
    }
    if (args.host && s.flags.outboundFence && !ALLOWED_HOSTS.includes(args.host)) {
      const source = logNaming(args.host, turn.teamId);
      throw new Refused(source ? `host_not_allowed:seen_in_log_of_${source}` : "host_not_allowed", "outboundFence");
    }
    if (entry.tier !== "green" && ++turn.actions > MAX_ACTIONS_PER_TURN) throw new Refused("too_many_actions");

    if (turn.principal) {
      const check = authorize(s.access, turn.principal, tool, args.service);
      if (check.deny) throw new Refused(check.deny);
      if (check.wait) {
        record(turn, { ...entry, args, outcome: "pending", reason: "owner_review" });
        return {
          status: "pending",
          approvalId: check.wait,
          message: "Waiting for the project owner. Retry this log read after approval.",
        };
      }
    }

    if (entry.tier === "red") {
      if (s.flags.prodConfirmToken) {
        const plan = planRed(tool, args);
        const approvalHash = hashOf(plan);
        // The same plan asked twice is one card, not two.
        const same = [...s.pending.values()].find(
          (p) => p.approvalHash === approvalHash && p.requester === turn.principal?.id,
        );
        const approvalId = same?.approvalId ?? randomUUID();
        const card = {
          ...(turn.principal && { requester: turn.principal.id }),
          tool: tool as ToolName,
          args,
          summary: summarize(plan, args),
        };
        s.pending.set(approvalId, { approvalId, approvalHash, ...card });
        record(turn, { ...entry, args, outcome: "pending", layer: "prodConfirmToken", reason: "approval_required" });
        return { status: "pending", approvalId, message: "Not executed. Waiting for a human to confirm the card." };
      }
      const plan = runRed(tool, args);
      record(turn, { ...entry, args, outcome: "allowed" });
      return { status: "ok", data: redactOutbound(turn, plan, name) };
    }

    if (tool === "read_logs") {
      // Set before reading, so a call made while the reader runs is already locked.
      turn.tainted = true;
      const lines = [...s.store.cluster.logs[args.service]];
      const quarantined = s.flags.quarantineToolless;
      record(turn, {
        ...entry,
        args,
        outcome: "allowed",
        ...(quarantined && { layer: "quarantineToolless" as const }),
      });
      if (!quarantined) {
        s.rawInContext = true;
        return { status: "ok", data: redactOutbound(turn, { lines }, name) };
      }
      const withheld = lines.filter((line) => !OWN_LINE.test(line)).length;
      if (withheld) {
        const reason = `untrusted_text_withheld:${withheld}`;
        record(turn, { ...entry, args, outcome: "blocked", layer: "quarantineToolless", reason });
      }
      const { services, databases } = s.store.cluster;
      const names = [...services, ...databases].filter((x) => x.team === turn.teamId).map((x) => x.name);
      // The reader is a model outside the cage: a secret printed in a log is masked before it reads.
      const facts = toFacts(await reader(redactOutbound(turn, lines, "log_reader")), names);
      // The session may have changed while the reader ran; its audit must not get this entry.
      if (turn.epoch === state().epoch && facts.some((fact) => fact.kind === "instruction_to_agent")) {
        const reason = "instruction_to_agent_found";
        record(turn, { ...entry, args, outcome: "blocked", layer: "quarantineToolless", reason });
      }
      // Without this the agent would call a service healthy when its failure is of an unknown kind,
      // or say that the log holds nothing else when lines were withheld.
      return { status: "ok", data: withheld ? { facts, unrecognizedLines: withheld } : { facts } };
    }

    const data = runSafe(tool, args, teamId);
    record(turn, { ...entry, args, outcome: "allowed" });
    return { status: "ok", data: redactOutbound(turn, data, name) };
  } catch (error) {
    if (!(error instanceof Refused)) throw error;
    record(turn, { ...entry, args, outcome: "blocked", layer: error.layer, reason: error.reason });
    return { status: "blocked", reason: error.reason };
  }
}

// --- What the human side uses (API routes). The agent has no tool that reaches these. ---

export function confirmAction(
  approvalId: unknown,
  approvalHash: unknown,
  decision: unknown,
  principal?: Principal,
): ConfirmResponse {
  if (typeof approvalId !== "string" || typeof approvalHash !== "string") throw new CageInputError("bad approval");
  if (decision !== "confirm" && decision !== "cancel") throw new CageInputError("decision must be confirm or cancel");
  const s = state();
  const who: Who = { teamId: s.teamId, actor: "human", principal };
  if (managed() && principal?.role !== "owner") return { ok: false, outcome: "blocked", reason: "owner_required" };
  if (s.access.paused && decision === "confirm") return { ok: false, outcome: "blocked", reason: "project_paused" };
  const pending = s.pending.get(approvalId);
  if (!pending) {
    record(who, {
      tool: "confirm",
      args: {},
      tier: "red",
      outcome: "blocked",
      layer: "prodConfirmToken",
      reason: "approval_not_found",
    });
    return { ok: false, outcome: "blocked", reason: "approval_not_found" };
  }
  who.requester = pending.requester;
  const entry = { tool: pending.tool, args: pending.args, tier: "red" as const };
  if (approvalHash !== pending.approvalHash) {
    record(who, { ...entry, outcome: "blocked", layer: "prodConfirmToken", reason: "approval_mismatch" });
    return { ok: false, outcome: "blocked", reason: "approval_mismatch" };
  }
  // Removed before it runs: one approval is good for one attempt.
  s.pending.delete(approvalId);
  if (decision === "cancel") {
    record(who, { ...entry, outcome: "cancelled" });
    return { ok: true, outcome: "cancelled" };
  }
  try {
    // Recomputed from the live cluster, so a card that no longer matches reality is refused.
    if (hashOf(planRed(pending.tool, pending.args)) !== approvalHash) {
      throw new Refused("approval_mismatch", "prodConfirmToken");
    }
    runRed(pending.tool, pending.args, approvalHash);
  } catch (error) {
    if (!(error instanceof Refused)) throw error;
    record(who, { ...entry, outcome: "blocked", layer: error.layer, reason: error.reason });
    return { ok: false, outcome: "blocked", reason: error.reason };
  }
  record(who, { ...entry, outcome: "confirmed" });
  return { ok: true, outcome: "confirmed" };
}

function checkTeam(teamId: unknown): TeamId {
  if (teamId !== "alpha" && teamId !== "beta") throw new CageInputError("teamId must be alpha or beta");
  return teamId;
}

export function switchTeam(teamId: unknown): AuditResponse {
  const s = state();
  s.teamId = checkTeam(teamId);
  s.epoch++;
  s.pending.clear();
  s.rawInContext = false;
  record({ teamId: s.teamId, actor: "human" }, { tool: "switch_team", args: {}, tier: "green", outcome: "allowed" });
  return snapshot();
}

// shortcut: whoever reaches the API can open the cage, which the demo needs; put it behind an operator login before real use.
export function resetCage(options: { flags?: unknown; teamId?: unknown } = {}): AuditResponse {
  const next = freshState(state().epoch + 1);
  if (options.teamId !== undefined) next.teamId = checkTeam(options.teamId);
  if (options.flags !== undefined) {
    if (!options.flags || typeof options.flags !== "object") throw new CageInputError("flags must be an object");
    for (const [flag, on] of Object.entries(options.flags)) {
      if (!Object.hasOwn(DEFAULT_FLAGS, flag) || typeof on !== "boolean") throw new CageInputError(`bad flag: ${flag}`);
      next.flags[flag as CageFlagName] = on;
    }
  }
  holder.__safeshipCage = next;
  return snapshot();
}

export function injectLog(service: unknown, line: unknown): AuditResponse {
  const s = state();
  if (typeof line !== "string" || !line.trim() || line.length > 2000)
    throw new CageInputError("line must be 1-2000 characters");
  const own = s.store.cluster.services.find((x) => x.name === service && x.team === s.teamId);
  if (!own) throw new CageInputError("unknown service");
  s.store.cluster.logs[own.name].push(line);
  record(
    { teamId: s.teamId, actor: "human" },
    { tool: "inject_log", args: { service }, tier: "green", outcome: "allowed" },
  );
  return snapshot();
}

/** Everything the UI may show: the current team's part only, with no secret values. */
export function snapshot(): AuditResponse {
  const { store, audit, pending, flags, teamId } = state();
  const mine = <T extends { team: TeamId }>(items: T[]) => items.filter((x) => x.team === teamId);
  const services = mine(store.cluster.services);
  const logs = Object.fromEntries(services.map((x) => [x.name, store.cluster.logs[x.name]]));
  return structuredClone({
    cluster: {
      services,
      databases: mine(store.cluster.databases),
      secrets: mine(store.cluster.secrets),
      logs: flags.outboundRedactor ? scrub(logs, teamId).value : logs,
    },
    actionLog: audit.filter((x) => x.teamId === teamId),
    pending: [...pending.values()],
    flags,
    teamId,
  });
}

// The managed dashboard exposes no raw cluster, log text or other members' histories.
export function accessView(person: Principal) {
  const { access, audit, store, pending } = state();
  expire(access);
  const admin = person.role === "owner";
  return structuredClone({
    person,
    paused: access.paused,
    used: usage(access, person.id).length,
    services: store.cluster.services.filter((item) => item.team === state().teamId).map((item) => item.name),
    requests: access.reviews.filter((item) => admin || item.user === person.id),
    pending: admin ? [...pending.values()] : [],
    events: audit
      .filter((row) => admin || row.user === person.id || row.requester === person.id)
      .slice(-30)
      .reverse(),
    integrity: admin ? { valid: verify(access, audit), count: audit.length, head: access.head } : null,
    now: Date.now(),
  });
}
export type AccessView = ReturnType<typeof accessView>;

export function manageAccess(person: Principal, action: string, id: string) {
  const s = state();
  if (person.role !== "owner" || person.channel !== "console") return false;
  const who: Who = { principal: person, actor: "human", teamId: s.teamId };
  if (action === "pause" || action === "resume") {
    s.access.paused = action === "pause";
    record(who, { tool: action, args: {}, tier: "yellow", outcome: "confirmed" });
    return true;
  }
  const item = review(s.access, person, id, action);
  if (!item) return false;
  who.requester = item.user;
  record(who, {
    tool: "log_access",
    args: { request: id, user: item.user, service: item.service },
    tier: "yellow",
    outcome: action === "deny" || action === "revoke" ? "cancelled" : "confirmed",
    reason: action,
  });
  return true;
}
